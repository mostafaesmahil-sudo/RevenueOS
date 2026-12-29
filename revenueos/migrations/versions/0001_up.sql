-- RevenueOS foundation. Runs as the owner. The program connects as revenueos_app, which owns nothing.
create function current_org() returns uuid language sql stable as $$ select nullif(current_setting('app.org_id', true), '')::uuid $$;
create function current_person() returns uuid language sql stable as $$ select nullif(current_setting('app.user_id', true), '')::uuid $$;

-- ------------------------------------------------------------ currencies
create table currency (code text primary key check (code ~ '^[A-Z]{3}$'), places int not null check (places between 0 and 3), unique (code, places));
insert into currency values ('SAR',2),('AED',2),('QAR',2),('EGP',2),('USD',2),('EUR',2),('GBP',2),('KWD',3),('BHD',3),('OMR',3),('JOD',3),('JPY',0);

-- ------------------------------------------------------------ organisations and people
create table organization (id uuid primary key default gen_random_uuid(), name text not null check (btrim(name) <> ''), reporting_currency text not null references currency(code), created_at timestamptz not null default now());
create table app_user (id uuid primary key default gen_random_uuid(), email text not null check (email like '%_@_%'), name text not null, password_hash text not null, active boolean not null default true,
  failed_count int not null default 0, locked_until timestamptz, created_at timestamptz not null default now());
create unique index app_user_email on app_user (lower(email));
create table membership (org_id uuid not null references organization, user_id uuid not null references app_user, role text not null check (role in ('admin','preparer','reviewer','auditor')), created_at timestamptz not null default now(), primary key (org_id, user_id));
create table user_session (token_hash text primary key, user_id uuid not null, org_id uuid not null, created_at timestamptz not null default now(), expires_at timestamptz not null, ended_at timestamptz,
  foreign key (org_id, user_id) references membership (org_id, user_id) on delete cascade);

-- ------------------------------------------------------------ reference data
-- unique (org_id, id) lets every link name the organisation too: a record can never point into another organisation.
create table legal_entity (id uuid primary key default gen_random_uuid(), org_id uuid not null references organization, code text not null, name text not null, country text not null check (country ~ '^[A-Z]{2}$'), currency text not null references currency(code), active boolean not null default true, created_at timestamptz not null default now(), unique (org_id, id), unique (org_id, code));
create table branch (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, code text not null, name text not null, active boolean not null default true, created_at timestamptz not null default now(), unique (org_id, id), unique (org_id, code), foreign key (org_id, entity_id) references legal_entity (org_id, id));
create table provider (id uuid primary key default gen_random_uuid(), org_id uuid not null references organization, code text not null, name text not null, kind text not null check (kind in ('provider','acquirer','both')), active boolean not null default true, created_at timestamptz not null default now(), unique (org_id, id), unique (org_id, code));
-- weekend: 1 = Monday ... 7 = Sunday
create table calendar (id uuid primary key default gen_random_uuid(), org_id uuid not null references organization, name text not null, weekend int[] not null check (weekend <@ array[1,2,3,4,5,6,7] and cardinality(weekend) < 7), created_at timestamptz not null default now(), unique (org_id, id), unique (org_id, name));
create table holiday (org_id uuid not null, calendar_id uuid not null, day date not null, name text not null, primary key (org_id, calendar_id, day), foreign key (org_id, calendar_id) references calendar (org_id, id));
create table payment_method (id uuid primary key default gen_random_uuid(), org_id uuid not null references organization, code text not null, name text not null, family text not null check (family in ('card','cash','wallet','delivery','other')), active boolean not null default true, created_at timestamptz not null default now(), unique (org_id, id), unique (org_id, code));
create table bank_account (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, bank_name text not null, number text not null, currency text not null references currency(code), active boolean not null default true, created_at timestamptz not null default now(), unique (org_id, id), unique (org_id, number), foreign key (org_id, entity_id) references legal_entity (org_id, id));
create table terminal (id uuid primary key default gen_random_uuid(), org_id uuid not null, provider_id uuid not null, branch_id uuid not null, code text not null, active boolean not null default true, created_at timestamptz not null default now(), unique (org_id, id), unique (org_id, provider_id, code), foreign key (org_id, provider_id) references provider (org_id, id), foreign key (org_id, branch_id) references branch (org_id, id));
create table data_source (id uuid primary key default gen_random_uuid(), org_id uuid not null references organization, kind text not null check (kind in ('pos','provider','bank')), name text not null, provider_id uuid, bank_account_id uuid, active boolean not null default true, created_at timestamptz not null default now(), unique (org_id, id), unique (org_id, name),
  foreign key (org_id, provider_id) references provider (org_id, id), foreign key (org_id, bank_account_id) references bank_account (org_id, id),
  check ((kind = 'provider') = (provider_id is not null) and (kind = 'bank') = (bank_account_id is not null)));

-- ------------------------------------------------------------ files and original rows
create table import_batch (id uuid primary key default gen_random_uuid(), org_id uuid not null, source_id uuid not null, file_name text not null, file_size bigint not null check (file_size > 0), sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  status text not null default 'loading' check (status in ('loading','finished','failed')), rows_read int, rows_rejected int, created_by uuid not null, created_at timestamptz not null default now(), finished_at timestamptz,
  unique (org_id, id), foreign key (org_id, source_id) references data_source (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id),
  check (status <> 'finished' or (rows_read is not null and rows_rejected between 0 and rows_read and finished_at is not null)));
create unique index import_once on import_batch (org_id, source_id, sha256) where status <> 'failed';
create table source_row (id bigint generated always as identity primary key, org_id uuid not null, batch_id uuid not null, sheet text not null default '', row_no int not null check (row_no > 0), cells jsonb not null, quality text not null check (quality in ('accepted','warned','rejected')), reasons text[] not null default '{}',
  unique (org_id, id), unique (batch_id, sheet, row_no), foreign key (org_id, batch_id) references import_batch (org_id, id), check (quality = 'accepted' or cardinality(reasons) > 0));

-- ------------------------------------------------------------ canonical transactions
-- places travels with the currency, so the database itself refuses 10.005 SAR and accepts 10.005 KWD.
create table txn (id bigint generated always as identity primary key, org_id uuid not null, side text not null check (side in ('pos','provider','bank')), kind text not null check (kind in ('sale','refund','reversal','chargeback','settlement','fee','adjustment','other')),
  entity_id uuid, branch_id uuid, terminal_id uuid, provider_id uuid, bank_account_id uuid, method_id uuid, txn_date date not null, txn_time time, posting_date date,
  currency text not null, places int not null, amount numeric(20,3) not null check (amount <> 0 and amount = round(amount, places)),
  reference text not null default '', auth_code text not null default '', batch_code text not null default '', terminal_code text not null default '', channel text not null default '', description text not null default '',
  version int not null default 1 check (version > 0), replaces_id bigint, reason text not null default '', created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), unique (org_id, id, currency, places), unique (org_id, replaces_id), foreign key (currency, places) references currency (code, places),
  foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, branch_id) references branch (org_id, id), foreign key (org_id, terminal_id) references terminal (org_id, id), foreign key (org_id, provider_id) references provider (org_id, id),
  foreign key (org_id, bank_account_id) references bank_account (org_id, id), foreign key (org_id, method_id) references payment_method (org_id, id), foreign key (org_id, replaces_id) references txn (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id),
  check ((version = 1) = (replaces_id is null)), check (version = 1 or btrim(reason) <> ''), check (kind <> 'sale' or amount > 0), check (kind <> 'refund' or amount < 0));
create index txn_by_date on txn (org_id, side, txn_date);
create index txn_by_reference on txn (org_id, reference) where reference <> '';
-- Fees and VAT are positive when they cost the merchant, and always in the currency of the transaction.
create table txn_component (org_id uuid not null, txn_id bigint not null, kind text not null check (kind in ('fee','vat_on_fee','other_deduction')), currency text not null, places int not null, amount numeric(20,3) not null check (amount = round(amount, places)),
  primary key (txn_id, kind), foreign key (org_id, txn_id, currency, places) references txn (org_id, id, currency, places));
create table txn_source (org_id uuid not null, txn_id bigint not null, source_row_id bigint not null, primary key (txn_id, source_row_id), foreign key (org_id, txn_id) references txn (org_id, id), foreign key (org_id, source_row_id) references source_row (org_id, id));
create index txn_source_row on txn_source (source_row_id);

-- ------------------------------------------------------------ audit
create table audit_log (id bigint generated always as identity primary key, org_id uuid, user_id uuid, at timestamptz not null default now(), action text not null, record text not null, record_id text not null, before jsonb, after jsonb);
create index audit_by_org on audit_log (org_id, id);
create index audit_by_record on audit_log (org_id, record, record_id);

create function audit_row() returns trigger language plpgsql security definer set search_path = public, pg_temp as $$
declare a jsonb; b jsonb; x jsonb;
begin
  if tg_op <> 'INSERT' then b := to_jsonb(old) - 'password_hash'; end if;
  if tg_op <> 'DELETE' then a := to_jsonb(new) - 'password_hash'; end if;
  if tg_op = 'UPDATE' and a = b then
    if to_jsonb(new) = to_jsonb(old) then return null; end if;
    a := a || '{"password": "changed"}';
  end if;
  x := coalesce(a, b);
  insert into audit_log (org_id, user_id, action, record, record_id, before, after)
  values (coalesce(case when tg_table_name = 'organization' then (x->>'id')::uuid else (x->>'org_id')::uuid end, current_org()), current_person(), lower(tg_op), tg_table_name,
          coalesce(x->>'id', concat_ws('/', x->>'calendar_id', x->>'day', x->>'user_id')), b, a);
  return null;
end $$;
-- Events that change no record, such as a sign-in or a refused action.
create function audit_event(what text, detail jsonb) returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin insert into audit_log (org_id, user_id, action, record, record_id, after) values (current_org(), current_person(), what, 'event', '', detail); end $$;

create function never_change() returns trigger language plpgsql as $$ begin raise exception '% keeps its history: records are added, never changed or deleted', tg_table_name using errcode = 'restrict_violation'; end $$;
-- Every canonical transaction must show where it came from before the work is saved.
create function needs_source() returns trigger language plpgsql as $$
begin
  if not exists (select 1 from txn_source where txn_id = new.id) then raise exception 'Transaction % has no original row', new.id using errcode = 'restrict_violation'; end if;
  return null;
end $$;
-- A correction continues the chain it replaces.
create function next_version() returns trigger language plpgsql as $$
begin
  if new.replaces_id is not null and not exists (select 1 from txn where id = new.replaces_id and org_id = new.org_id and side = new.side and version = new.version - 1) then
    raise exception 'A correction must be the next version of the same record' using errcode = 'restrict_violation'; end if;
  return null;
end $$;
-- A finished or failed import is closed.
create function closed_batch() returns trigger language plpgsql as $$
begin
  if old.status <> 'loading' then raise exception 'This import is closed' using errcode = 'restrict_violation'; end if;
  if new.status = 'finished' and (select row(count(*), count(*) filter (where quality = 'rejected')) from source_row where batch_id = new.id) is distinct from row(new.rows_read::bigint, new.rows_rejected::bigint) then
    raise exception 'The rows stored do not equal the rows read' using errcode = 'restrict_violation'; end if;
  return new;
end $$;
create function open_batch() returns trigger language plpgsql as $$
begin
  if exists (select 1 from added a left join import_batch b on b.id = a.batch_id where b.status is distinct from 'loading') then raise exception 'This import is closed' using errcode = 'restrict_violation'; end if;
  return null;
end $$;
create trigger closed before update on import_batch for each row execute function closed_batch();
create trigger open_only after insert on source_row referencing new table as added for each statement execute function open_batch();
create constraint trigger has_source after insert on txn deferrable initially deferred for each row execute function needs_source();
create trigger versions after insert on txn for each row when (new.version > 1) execute function next_version();

do $$ declare t text; begin
  foreach t in array array['source_row','txn','txn_component','txn_source','audit_log'] loop
    execute format('create trigger history before update or delete or truncate on %I for each statement execute function never_change()', t);
  end loop;
  foreach t in array array['organization','app_user','membership','legal_entity','branch','provider','calendar','holiday','payment_method','bank_account','terminal','data_source','import_batch'] loop
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
  -- one organisation cannot see or write the rows of another
  foreach t in array array['membership','user_session','legal_entity','branch','provider','calendar','holiday','payment_method','bank_account','terminal','data_source','import_batch','source_row','txn','txn_component','txn_source','audit_log'] loop
    execute format('alter table %I enable row level security', t);
    execute format('create policy own_org on %I using (org_id = current_org()) with check (org_id = current_org())', t);
  end loop;
end $$;
alter table organization enable row level security;
create policy own_org on organization using (id = current_org()) with check (id = current_org());
create policy my_orgs on membership for select using (user_id = current_person());
alter table app_user enable row level security;
create policy colleagues on app_user for select using (id = current_person() or exists (select 1 from membership m where m.user_id = app_user.id and m.org_id = current_org()));

-- ------------------------------------------------------------ sign-in: the few things that happen before an organisation is known
create function auth_lookup(who text) returns table (id uuid, password_hash text, active boolean, locked boolean) language sql stable security definer set search_path = public, pg_temp as $$
  select u.id, u.password_hash, u.active, coalesce(u.locked_until > now(), false) from app_user u where lower(u.email) = lower(who) $$;
create function auth_result(who uuid, ok boolean, tries int, minutes int) returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if ok then update app_user set failed_count = 0, locked_until = null where id = who and (failed_count > 0 or locked_until is not null);
  else
    update app_user set failed_count = case when failed_count + 1 >= tries then 0 else failed_count + 1 end, locked_until = case when failed_count + 1 >= tries then now() + make_interval(mins => minutes) else locked_until end where id = who and coalesce(locked_until <= now(), true);
  end if;
end $$;
create function session_lookup(hash text) returns table (user_id uuid, org_id uuid, role text, name text, email text) language sql stable security definer set search_path = public, pg_temp as $$
  select s.user_id, s.org_id, m.role, u.name, u.email from user_session s join membership m using (org_id, user_id) join app_user u on u.id = s.user_id where s.token_hash = hash and s.ended_at is null and s.expires_at > now() and u.active $$;
create function user_create(mail text, full_name text, hash text) returns uuid language sql security definer set search_path = public, pg_temp as $$
  insert into app_user (email, name, password_hash) values (mail, full_name, hash) returning id $$;

-- ------------------------------------------------------------ what the program may do
revoke all on all functions in schema public from public;
grant usage on schema public to revenueos_app;
grant select on all tables in schema public to revenueos_app;
revoke select on app_user from revenueos_app;
grant select (id, email, name, active, created_at) on app_user to revenueos_app;
grant insert on legal_entity, branch, provider, calendar, holiday, payment_method, bank_account, terminal, data_source, membership, user_session, import_batch, source_row, txn, txn_component, txn_source to revenueos_app;
do $$ declare t text; begin  -- numbers may be reserved for a bulk import
  foreach t in array array['source_row','txn'] loop execute format('grant usage on sequence %s to revenueos_app', pg_get_serial_sequence(t, 'id')); end loop;
end $$;
grant update (name, active) on legal_entity, branch, provider, payment_method, data_source to revenueos_app;
grant update (active) on bank_account, terminal to revenueos_app;
grant update (name, weekend) on calendar to revenueos_app;
grant update (role) on membership to revenueos_app;
grant update (ended_at) on user_session to revenueos_app;
grant update (status, rows_read, rows_rejected, finished_at) on import_batch to revenueos_app;
grant delete on holiday, membership to revenueos_app;
grant execute on function current_org(), current_person(), audit_event(text, jsonb), auth_lookup(text), auth_result(uuid, boolean, int, int), session_lookup(text), user_create(text, text, text) to revenueos_app;
