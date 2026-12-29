alter table txn add column scheme text not null default '', add column merchant_code text not null default '';

-- How a provider pays. A change is a new version, and it counts only after a second person approved it.
create table settlement_rule (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, provider_id uuid not null, version int not null check (version > 0), params jsonb not null, created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), unique (org_id, entity_id, provider_id, version), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, provider_id) references provider (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create table settlement_rule_approval (rule_id uuid primary key, org_id uuid not null, approved_by uuid not null, created_at timestamptz not null default now(), foreign key (org_id, rule_id) references settlement_rule (org_id, id), foreign key (org_id, approved_by) references membership (org_id, user_id));
create function second_person() returns trigger language plpgsql as $$
begin
  if new.approved_by is distinct from current_person() or exists (select 1 from settlement_rule where id = new.rule_id and created_by = new.approved_by) then raise exception 'A second person must approve this' using errcode = 'restrict_violation'; end if;
  return new;
end $$;
create trigger second_person before insert on settlement_rule_approval for each row execute function second_person();

create table recon_run (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, date_from date not null, date_to date not null, as_of date, engine text not null, limits jsonb not null, inputs jsonb not null, rules jsonb not null, input_print text not null,
  status text not null default 'running' check (status in ('running','finished')), totals jsonb, result_print text, created_by uuid not null, created_at timestamptz not null default now(), finished_at timestamptz,
  unique (org_id, id), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id), check (date_from <= date_to), check (status <> 'finished' or (totals is not null and result_print is not null and finished_at is not null)));
create table settlement (id bigint generated always as identity primary key, org_id uuid not null, run_id uuid not null, label text not null, provider_id uuid, due date not null, currency text not null, places int not null, gross numeric(20,3) not null, fee numeric(20,3) not null, vat numeric(20,3) not null, net numeric(20,3) not null check (net = gross - fee - vat),
  basis text not null, sales int not null, terminals text[] not null, batches text[] not null, scheme text not null, approved boolean, margin boolean not null,
  unique (org_id, run_id, id), unique (run_id, label), foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, provider_id) references provider (org_id, id), foreign key (currency, places) references currency (code, places));
create table settlement_line (org_id uuid not null, run_id uuid not null, settlement_id bigint not null, txn_id bigint not null, primary key (run_id, txn_id), foreign key (org_id, run_id, settlement_id) references settlement (org_id, run_id, id), foreign key (org_id, txn_id) references txn (org_id, id));
create table recon_match (id bigint generated always as identity primary key, org_id uuid not null, run_id uuid not null, step int not null check (step in (1,3)), rule text not null, type text not null, final boolean not null, difference numeric(20,3) not null, days int not null, currency text not null references currency(code), why text not null check (why <> ''),
  unique (org_id, run_id, id), foreign key (org_id, run_id) references recon_run (org_id, id));
-- The amount of a record that this match uses. One record may be shared by several matches, but never beyond its own amount.
create table match_line (org_id uuid not null, run_id uuid not null, match_id bigint not null, side text not null check (side in ('left','right')), txn_id bigint, settlement_id bigint, part text not null check (part in ('','net','gross','charges')), amount numeric(20,3) not null check (amount <> 0),
  unique nulls not distinct (match_id, txn_id, settlement_id, part), check ((txn_id is null) <> (settlement_id is null)), check ((part = '') = (settlement_id is null)),
  foreign key (org_id, run_id, match_id) references recon_match (org_id, run_id, id), foreign key (org_id, txn_id) references txn (org_id, id), foreign key (org_id, run_id, settlement_id) references settlement (org_id, run_id, id));
create index match_line_txn on match_line (txn_id) where txn_id is not null;
create table finding (id bigint generated always as identity primary key, org_id uuid not null, run_id uuid not null, step int not null, kind text not null, sentence text not null, unique (org_id, run_id, id), foreign key (org_id, run_id) references recon_run (org_id, id));
create table open_item (id bigint generated always as identity primary key, org_id uuid not null, run_id uuid not null, step int not null, side text not null check (side in ('pos','provider','settlement','bank')), txn_id bigint, settlement_id bigint, amount numeric(20,3) not null check (amount <> 0),
  class text not null check (class in ('timing difference','unresolved variance','potential leakage','not card money')), finding_id bigint,
  check ((txn_id is null) <> (settlement_id is null)), foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, txn_id) references txn (org_id, id), foreign key (org_id, run_id, settlement_id) references settlement (org_id, run_id, id), foreign key (org_id, run_id, finding_id) references finding (org_id, run_id, id));
create index open_item_run on open_item (run_id, class, id);
create index match_run on recon_match (run_id, id);
create index finding_run on finding (run_id, id);

-- A run is closed only when every record in its scope is fully explained: matched, suggested or open, once.
create function closed_run() returns trigger language plpgsql set enable_nestloop = off as $$
declare n bigint;
begin
  if old.status <> 'running' then raise exception 'This run is closed' using errcode = 'restrict_violation'; end if;
  if new.status <> 'finished' then return new; end if;
  with used as (select step, txn_id, sum(amount) as amount from (select m.step, l.txn_id, l.amount from match_line l join recon_match m on m.id = l.match_id where l.run_id = new.id and m.run_id = new.id and l.txn_id is not null union all select step, txn_id, amount from open_item where run_id = new.id and txn_id is not null) x group by 1, 2),
       newest as (select t.* from txn t left join txn r on r.replaces_id = t.id and r.org_id = t.org_id where t.entity_id = new.entity_id and t.org_id = new.org_id and r.id is null)
  select count(*) into n from newest t full join used u on u.txn_id = t.id and u.step = case t.side when 'bank' then 3 else 1 end
    where t.id is null or abs(u.amount) > abs(t.amount) or sign(u.amount) <> sign(t.amount) or (t.txn_date between new.date_from and new.date_to and t.amount is distinct from u.amount);
  if n > 0 then raise exception 'Control failed: % records are not fully explained', n using errcode = 'restrict_violation'; end if;
  select count(*) into n from settlement s
    left join (select settlement_id, sum(amount) as amount from (select settlement_id, amount from match_line where run_id = new.id and settlement_id is not null union all select settlement_id, amount from open_item where run_id = new.id and settlement_id is not null) x group by 1) u on u.settlement_id = s.id
    left join (select l.settlement_id, count(*) as sales, sum(t.amount) as gross, sum(coalesce(f.fee, 0)) as fee, sum(coalesce(f.vat, 0)) as vat from settlement_line l join txn t on t.id = l.txn_id
      left join (select txn_id, sum(amount) filter (where kind = 'fee') as fee, sum(amount) filter (where kind = 'vat_on_fee') as vat from txn_component where org_id = new.org_id group by 1) f on f.txn_id = t.id where l.run_id = new.id group by 1) g on g.settlement_id = s.id
    where s.run_id = new.id and ((s.gross, s.fee, s.vat, s.sales::bigint) is distinct from (g.gross, g.fee, g.vat, g.sales) or (not s.margin and coalesce(u.amount, 0) <> s.net) or abs(coalesce(u.amount, 0)) > abs(s.net) + abs(s.fee) + abs(s.vat));
  if n > 0 then raise exception 'Control failed: % settlements do not add up', n using errcode = 'restrict_violation'; end if;
  select count(*) into n from recon_match m join (select l.match_id, coalesce(sum(l.amount) filter (where l.side = 'left'), 0) as a, coalesce(sum(l.amount) filter (where l.side = 'right'), 0) as b, count(distinct coalesce(t.currency, s.currency)) as currencies, min(coalesce(t.currency, s.currency)) as currency
      from match_line l left join txn t on t.id = l.txn_id left join settlement s on s.id = l.settlement_id where l.run_id = new.id group by 1) x on x.match_id = m.id
    where m.run_id = new.id and (x.b - x.a <> m.difference or x.currencies <> 1 or x.currency <> m.currency);
  if n > 0 or exists (select 1 from recon_match m left join match_line l on l.match_id = m.id where m.run_id = new.id and l.match_id is null) then raise exception 'Control failed: % matches do not balance', n using errcode = 'restrict_violation'; end if;
  return new;
end $$;
create trigger closed before update on recon_run for each row execute function closed_run();
create function open_run() returns trigger language plpgsql as $$
begin
  if exists (select 1 from (select distinct run_id from added) a left join recon_run r on r.id = a.run_id where r.status is distinct from 'running') then raise exception 'This run is closed' using errcode = 'restrict_violation'; end if;
  return null;
end $$;
do $$ declare t text; begin
  foreach t in array array['settlement','settlement_line','recon_match','match_line','finding','open_item'] loop
    execute format('create trigger open_only after insert on %I referencing new table as added for each statement execute function open_run()', t);
  end loop;
  foreach t in array array['settlement','settlement_line','recon_match','match_line','finding','open_item','settlement_rule','settlement_rule_approval'] loop
    execute format('create trigger history before update or delete or truncate on %I for each statement execute function never_change()', t);
  end loop;
  foreach t in array array['settlement_rule','settlement_rule_approval','recon_run'] loop
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
  foreach t in array array['settlement_rule','settlement_rule_approval','recon_run','settlement','settlement_line','recon_match','match_line','finding','open_item'] loop
    execute format('alter table %I enable row level security', t);
    execute format('create policy own_org on %I using (org_id = current_org()) with check (org_id = current_org())', t);
    execute format('grant select, insert on %I to revenueos_app', t);
  end loop;
  foreach t in array array['settlement','recon_match','finding'] loop execute format('grant usage on sequence %s to revenueos_app', pg_get_serial_sequence(t, 'id')); end loop;
end $$;
grant update (status, totals, result_print, finished_at) on recon_run to revenueos_app;
