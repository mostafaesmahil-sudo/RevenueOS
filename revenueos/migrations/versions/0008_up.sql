-- ------------------------------------------------------------ the accounts and the lines of the general ledger
create table ledger_account (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, code text not null check (btrim(code) <> ''), name text not null check (btrim(name) <> ''),
  role text not null check (role in ('bank','clearing','fees','vat','loss','other')), bank_account_id uuid,
  -- a sales account (clearing): which sales belong to it, and how their money is recognised
  channel text not null default '', provider_id uuid, cash boolean not null default false, words text not null default '', active boolean not null default true, created_at timestamptz not null default now(),
  unique (org_id, id), unique (org_id, entity_id, code), check ((role = 'bank') = (bank_account_id is not null)), check (role = 'clearing' or (channel = '' and provider_id is null and not cash and words = '')), check (not cash or btrim(words) <> ''), foreign key (org_id, provider_id) references provider (org_id, id), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, bank_account_id) references bank_account (org_id, id));
create unique index ledger_account_bank on ledger_account (org_id, bank_account_id) where active and bank_account_id is not null;
alter table data_source drop constraint data_source_kind_check, add constraint data_source_kind_check check (kind in ('pos','provider','bank','ledger'));
-- a debit is positive and a credit is negative, so money that comes into the bank has the same sign here as on the statement
create table ledger_entry (id bigint generated always as identity primary key, org_id uuid not null, entity_id uuid not null, source_row_id bigint not null, account_code text not null, entry_date date not null, currency text not null, places int not null, amount numeric(20,3) not null check (amount <> 0 and amount = round(amount, places)),
  reference text not null default '', document text not null default '', description text not null default '', created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), unique (source_row_id), foreign key (currency, places) references currency (code, places), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, source_row_id) references source_row (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create index ledger_entry_by_account on ledger_entry (org_id, entity_id, account_code, entry_date);

-- an imported ledger file is closed under the same control as every other file: each accepted row once, and the same total
create or replace function closed_batch() returns trigger language plpgsql set enable_nestloop = off as $$
declare n record; bad text; books boolean;
begin
  if old.status <> 'loading' then raise exception 'This import is closed' using errcode = 'restrict_violation'; end if;
  if new.status = 'finished' then
    select count(*) as all_rows, count(*) filter (where quality = 'rejected') as rejected, count(*) filter (where quality = 'ignored') as ignored into n from source_row where batch_id = new.id;
    if (n.all_rows, n.rejected, n.ignored) is distinct from (new.rows_read::bigint, new.rows_rejected::bigint, coalesce(new.rows_ignored, 0)::bigint) then
      raise exception 'The rows stored do not equal the rows read' using errcode = 'restrict_violation'; end if;
    select kind = 'ledger' into books from data_source where id = new.source_id;
    if books then
      if exists (select 1 from source_row s left join ledger_entry x on x.source_row_id = s.id where s.batch_id = new.id and (x.id is not null) <> (s.quality in ('accepted','warned'))) then
        raise exception 'Every accepted row needs one ledger line, and the others none' using errcode = 'restrict_violation'; end if;
    elsif exists (select 1 from source_row s left join txn_source l on l.source_row_id = s.id where s.batch_id = new.id group by s.id, s.quality having count(l.txn_id) <> case when s.quality in ('accepted','warned') then 1 else 0 end) then
      raise exception 'Every accepted row needs one transaction, and the others none' using errcode = 'restrict_violation'; end if;
    select string_agg(coalesce(d.currency, f.key), ', ') into bad from
      (select t.currency, sum(t.amount) as amount from source_row s join txn_source l on l.source_row_id = s.id join txn t on t.id = l.txn_id where not books and s.batch_id = new.id group by 1
       union all select x.currency, sum(x.amount) from source_row s join ledger_entry x on x.source_row_id = s.id where books and s.batch_id = new.id group by 1) d
      full join jsonb_each(coalesce(new.totals, '{}')) f on f.key = d.currency
      where coalesce(d.amount, 0) is distinct from (f.value->>'accepted')::numeric or (f.value->>'read')::numeric is distinct from (f.value->>'accepted')::numeric + (f.value->>'rejected')::numeric + (f.value->>'ignored')::numeric;
    if bad is not null then raise exception 'The amounts stored do not equal the amounts read (%)', bad using errcode = 'restrict_violation'; end if;
  end if;
  return new;
end $$;

-- ------------------------------------------------------------ people's decisions about ledger lines
create table ledger_decision (id uuid primary key default gen_random_uuid(), org_id uuid not null, ledger_account_id uuid not null, kind text not null check (kind = 'match'), currency text not null references currency(code), difference numeric(20,3) not null, reason text not null check (btrim(reason) <> ''), created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), foreign key (org_id, ledger_account_id) references ledger_account (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create table ledger_decision_line (org_id uuid not null, decision_id uuid not null, entry_id bigint, txn_id bigint, amount numeric(20,3) not null check (amount <> 0), unique nulls not distinct (decision_id, entry_id, txn_id), check ((entry_id is null) <> (txn_id is null)),
  foreign key (org_id, decision_id) references ledger_decision (org_id, id), foreign key (org_id, entry_id) references ledger_entry (org_id, id), foreign key (org_id, txn_id) references txn (org_id, id));
create table ledger_decision_verdict (decision_id uuid primary key, org_id uuid not null, approved boolean not null, note text not null default '' check (approved or btrim(note) <> ''), decided_by uuid not null, created_at timestamptz not null default now(), foreign key (org_id, decision_id) references ledger_decision (org_id, id), foreign key (org_id, decided_by) references membership (org_id, user_id));

-- ------------------------------------------------------------ one comparison of a ledger account with its bank account, frozen
create table ledger_run (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, ledger_account_id uuid not null, bank_account_id uuid not null, date_from date not null, date_to date not null check (date_to >= date_from), before_id uuid, card_run_id uuid, currency text not null references currency(code),
  ledger_balance numeric(20,3), bank_balance numeric(20,3), bank_balance_from text not null default '', inputs jsonb not null, status text not null default 'running' check (status in ('running','finished')), totals jsonb, created_by uuid not null, created_at timestamptz not null default now(), finished_at timestamptz,
  unique (org_id, id), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, ledger_account_id) references ledger_account (org_id, id), foreign key (org_id, bank_account_id) references bank_account (org_id, id), foreign key (org_id, before_id) references ledger_run (org_id, id), foreign key (org_id, card_run_id) references recon_run (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create table ledger_match (id bigint generated always as identity primary key, org_id uuid not null, run_id uuid not null, rule text not null, final boolean not null, difference numeric(20,3) not null, why text not null check (why <> ''), card_match_id bigint, decision_id uuid,
  unique (org_id, run_id, id), foreign key (org_id, run_id) references ledger_run (org_id, id), foreign key (org_id, decision_id) references ledger_decision (org_id, id));
create table ledger_match_line (org_id uuid not null, run_id uuid not null, match_id bigint not null, entry_id bigint, txn_id bigint, amount numeric(20,3) not null check (amount <> 0), unique nulls not distinct (run_id, entry_id, txn_id), check ((entry_id is null) <> (txn_id is null)),
  foreign key (org_id, run_id, match_id) references ledger_match (org_id, run_id, id), foreign key (org_id, entry_id) references ledger_entry (org_id, id), foreign key (org_id, txn_id) references txn (org_id, id));
create index ledger_match_line_of on ledger_match_line (match_id);
create table ledger_open (id bigint generated always as identity primary key, org_id uuid not null, run_id uuid not null, entry_id bigint, txn_id bigint, amount numeric(20,3) not null check (amount <> 0), class text not null check (class in ('timing difference','not on the statement','not in the ledger','fee to book','deposit to book')), why text not null default '', carried boolean not null, card_match_id bigint,
  unique nulls not distinct (run_id, entry_id, txn_id), check ((entry_id is null) <> (txn_id is null)), foreign key (org_id, run_id) references ledger_run (org_id, id), foreign key (org_id, entry_id) references ledger_entry (org_id, id), foreign key (org_id, txn_id) references txn (org_id, id));

-- Closed only when every line of the period, and every line carried from the run before, is there exactly once with its whole amount.
create function closed_ledger_run() returns trigger language plpgsql as $$
declare n bigint; code text;
begin
  if old.status <> 'running' then raise exception 'This run is closed' using errcode = 'restrict_violation'; end if;
  if new.status <> 'finished' then return new; end if;
  select a.code into code from ledger_account a where a.id = new.ledger_account_id;
  -- one number for both kinds: a ledger line keeps its number, a bank line has it with a minus
  with used as (select k, sum(amount) as amount from (select coalesce(entry_id, -txn_id) as k, amount from ledger_match_line where run_id = new.id union all select coalesce(entry_id, -txn_id), amount from ledger_open where run_id = new.id) x group by 1),
       before as (select coalesce(entry_id, -txn_id) as k from ledger_open where run_id = new.before_id),
       scope as (select e.id as k, e.amount, e.entry_date as day from ledger_entry e where e.org_id = new.org_id and e.entity_id = new.entity_id and e.account_code = code and e.currency = new.currency
         union all select -t.id, t.amount, t.txn_date from txn t where t.org_id = new.org_id and t.side = 'bank' and t.bank_account_id = new.bank_account_id and t.currency = new.currency and not exists (select 1 from txn r where r.replaces_id = t.id and r.org_id = t.org_id))
  select count(*) into n from (select s.*, b.k is not null as kept from scope s left join before b on b.k = s.k) s full join used u on u.k = s.k
    where s.day is null or (u.amount is null and (s.kept or s.day between new.date_from and new.date_to)) or (u.amount is not null and u.amount <> s.amount);
  if n > 0 then raise exception 'Control failed: % lines are not fully explained', n using errcode = 'restrict_violation'; end if;
  select count(*) into n from ledger_match m where m.run_id = new.id and m.difference is distinct from (select coalesce(sum(l.amount) filter (where l.txn_id is not null), 0) - coalesce(sum(l.amount) filter (where l.entry_id is not null), 0) from ledger_match_line l where l.match_id = m.id);
  if n > 0 then raise exception 'Control failed: % matches do not balance', n using errcode = 'restrict_violation'; end if;
  return new;
end $$;
create trigger closed before update on ledger_run for each row execute function closed_ledger_run();
create function open_ledger_run() returns trigger language plpgsql as $$
begin
  if exists (select 1 from (select distinct run_id from added) a left join ledger_run r on r.id = a.run_id where r.status is distinct from 'running') then raise exception 'This run is closed' using errcode = 'restrict_violation'; end if;
  return null;
end $$;

-- ------------------------------------------------------------ one proof of a sales account: its balance is the sales that were not collected yet
create table account_check (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, ledger_account_id uuid not null, date_from date not null, date_to date not null check (date_to >= date_from), before_id uuid, card_run_id uuid not null, currency text not null references currency(code), ledger_balance numeric(20,3),
  totals jsonb not null, created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, ledger_account_id) references ledger_account (org_id, id), foreign key (org_id, before_id) references account_check (org_id, id), foreign key (org_id, card_run_id) references recon_run (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
-- the sales behind the balance: one line for a sale, or one for a day when the money arrives without a file that names the sales
create table account_check_line (id bigint generated always as identity primary key, org_id uuid not null, check_id uuid not null, txn_id bigint, day date not null, amount numeric(20,3) not null check (amount <> 0), why text not null, carried boolean not null,
  foreign key (org_id, check_id) references account_check (org_id, id), foreign key (org_id, txn_id) references txn (org_id, id));
create index account_check_line_of on account_check_line (check_id, id);

-- ------------------------------------------------------------ closing a month
create table period_close (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, month date not null check (extract(day from month) = 1), kind text not null check (kind in ('close','reopen')), note text not null default '' check (kind = 'close' or btrim(note) <> ''), state jsonb not null, created_by uuid not null, created_at timestamptz not null default clock_timestamp(),
  unique (org_id, id), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create table period_close_verdict (close_id uuid primary key, org_id uuid not null, approved boolean not null, note text not null default '' check (approved or btrim(note) <> ''), decided_by uuid not null, created_at timestamptz not null default clock_timestamp(), foreign key (org_id, close_id) references period_close (org_id, id), foreign key (org_id, decided_by) references membership (org_id, user_id));
create function period_is_closed(o uuid, e uuid, d date) returns boolean language sql stable as $$
  select coalesce((select p.kind = 'close' from period_close p join period_close_verdict v on v.close_id = p.id and v.approved where p.org_id = o and p.entity_id = e and p.month = date_trunc('month', d)::date order by v.created_at desc limit 1), false) $$;
-- nothing new enters a closed month
create function month_open() returns trigger language plpgsql as $$
declare m date;
begin
  if not exists (select 1 from period_close where org_id = (select org_id from added limit 1)) then return null; end if;
  if tg_table_name = 'txn' then select x.d into m from (select distinct entity_id, org_id, date_trunc('month', txn_date)::date as d from added where entity_id is not null) x where period_is_closed(x.org_id, x.entity_id, x.d) limit 1;
  else select x.d into m from (select distinct entity_id, org_id, date_trunc('month', entry_date)::date as d from added) x where period_is_closed(x.org_id, x.entity_id, x.d) limit 1; end if;
  if m is not null then raise exception 'The month % is closed. Two people can open it again, or the file must not hold new lines of that month', to_char(m, 'YYYY-MM') using errcode = 'restrict_violation'; end if;
  return null;
end $$;
create trigger month_open after insert on txn referencing new table as added for each statement execute function month_open();
create trigger month_open after insert on ledger_entry referencing new table as added for each statement execute function month_open();

create function second_person_books() returns trigger language plpgsql as $$
declare first uuid;
begin
  if tg_table_name = 'period_close_verdict' then select created_by into first from period_close where id = new.close_id; else select created_by into first from ledger_decision where id = new.decision_id; end if;
  if new.decided_by is distinct from current_person() or first is null or first = new.decided_by then raise exception 'A second person must approve this' using errcode = 'restrict_violation'; end if;
  return new;
end $$;
create trigger second_person before insert on ledger_decision_verdict for each row execute function second_person_books();
create trigger second_person before insert on period_close_verdict for each row execute function second_person_books();

do $$ declare t text; begin
  foreach t in array array['ledger_match','ledger_match_line','ledger_open'] loop execute format('create trigger open_only after insert on %I referencing new table as added for each statement execute function open_ledger_run()', t); end loop;
  foreach t in array array['ledger_decision','ledger_run','account_check','period_close'] loop execute format('create trigger own_name before insert on %I for each row execute function own_name()', t); end loop;
  foreach t in array array['ledger_account','ledger_decision','ledger_decision_verdict','ledger_run','account_check','period_close','period_close_verdict'] loop execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t); end loop;
  foreach t in array array['ledger_entry','ledger_decision','ledger_decision_line','ledger_decision_verdict','ledger_match','ledger_match_line','ledger_open','account_check','account_check_line','period_close','period_close_verdict'] loop execute format('create trigger history before update or delete or truncate on %I for each statement execute function never_change()', t); end loop;
  foreach t in array array['ledger_account','ledger_entry','ledger_decision','ledger_decision_line','ledger_decision_verdict','ledger_run','ledger_match','ledger_match_line','ledger_open','account_check','account_check_line','period_close','period_close_verdict'] loop
    execute format('alter table %I enable row level security', t);
    execute format('create policy own_org on %I using (org_id = current_org()) with check (org_id = current_org())', t);
    execute format('grant select, insert on %I to revenueos_app', t);
  end loop;
  foreach t in array array['ledger_entry','ledger_match','ledger_open','account_check_line'] loop execute format('grant usage on sequence %s to revenueos_app', pg_get_serial_sequence(t, 'id')); end loop;
end $$;
grant update (name, active) on ledger_account to revenueos_app;
grant update (status, totals, finished_at) on ledger_run to revenueos_app;
revoke all on function closed_ledger_run(), open_ledger_run(), month_open(), second_person_books(), period_is_closed(uuid, uuid, date) from public;
grant execute on function period_is_closed(uuid, uuid, date) to revenueos_app;
