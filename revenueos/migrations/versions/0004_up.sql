alter table txn add column card_category text not null default '';
alter table recon_run add column contracts jsonb not null default '[]';

-- A contract is never edited. A change is a new version, and it counts only after a second person approved it.
create table fee_contract (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, provider_id uuid not null, version int not null check (version > 0), currency text not null, places int not null, valid_from date not null, valid_to date check (valid_to >= valid_from),
  level text not null check (level in ('sale','settlement')), rounding text not null check (rounding in ('half_up','half_even','down','up')), tolerance numeric(20,3) not null check (tolerance >= 0), document text not null check (btrim(document) <> ''), created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), unique (org_id, entity_id, provider_id, version), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, provider_id) references provider (org_id, id), foreign key (currency, places) references currency (code, places), foreign key (org_id, created_by) references membership (org_id, user_id));
create table fee_rule (id uuid primary key default gen_random_uuid(), org_id uuid not null, contract_id uuid not null, name text not null check (btrim(name) <> ''), applies text not null check (applies in ('sale','refund','reversal','chargeback','month')), scheme text not null default '', category text not null default '', branch_id uuid,
  rate numeric(9,6) not null check (abs(rate) <= 100), fixed numeric(20,3) not null check (fixed >= 0), minimum numeric(20,3) check (minimum >= 0), maximum numeric(20,3) check (maximum >= coalesce(minimum, 0)), vat_rate numeric(6,3) not null check (vat_rate between 0 and 100),
  unique (org_id, contract_id, id), unique nulls not distinct (contract_id, applies, scheme, category, branch_id), foreign key (org_id, contract_id) references fee_contract (org_id, id), foreign key (org_id, branch_id) references branch (org_id, id),
  check (rate >= 0 or applies in ('refund','reversal','chargeback')), check (applies <> 'month' or (rate = 0 and fixed > 0 and scheme = '' and category = '' and branch_id is null)));
create table fee_contract_approval (contract_id uuid primary key, org_id uuid not null, approved_by uuid not null, created_at timestamptz not null default now(), foreign key (org_id, contract_id) references fee_contract (org_id, id), foreign key (org_id, approved_by) references membership (org_id, user_id));

create table fee_assessment (id bigint generated always as identity primary key, org_id uuid not null, run_id uuid not null, level text not null check (level in ('sale','settlement','month')), txn_id bigint, settlement_id bigint, provider_id uuid, contract_id uuid, rule_id uuid, records int not null check (records > 0), currency text not null references currency(code),
  basis numeric(20,3), expected numeric(20,3), actual numeric(20,3), variance numeric(20,3) generated always as (actual - expected) stored, vat_expected numeric(20,3), vat_actual numeric(20,3),
  class text not null check (class in ('as agreed','within tolerance','VAT difference','proposed overcharge','undercharge','cannot assess')), note text not null,
  unique (org_id, run_id, id), check ((level = 'settlement') = (settlement_id is not null) and (level = 'settlement') = (txn_id is null)), check ((level = 'month') = (basis is null)), check (rule_id is null or contract_id is not null),
  check (class = 'cannot assess' or (contract_id is not null and expected is not null and actual is not null)), check (class = 'cannot assess' or case class when 'as agreed' then actual = expected when 'proposed overcharge' then actual > expected and rule_id is not null when 'undercharge' then actual < expected and rule_id is not null else true end),
  check (class in ('as agreed','within tolerance') or note <> ''),
  foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, txn_id) references txn (org_id, id), foreign key (org_id, run_id, settlement_id) references settlement (org_id, run_id, id), foreign key (org_id, provider_id) references provider (org_id, id), foreign key (org_id, contract_id) references fee_contract (org_id, id), foreign key (org_id, contract_id, rule_id) references fee_rule (org_id, contract_id, id));
create index fee_assessment_run on fee_assessment (run_id, class, id);
create table fee_assessment_line (org_id uuid not null, run_id uuid not null, assessment_id bigint not null, txn_id bigint not null, primary key (run_id, txn_id), foreign key (org_id, run_id, assessment_id) references fee_assessment (org_id, run_id, id), foreign key (org_id, txn_id) references txn (org_id, id));
create index fee_assessment_line_of on fee_assessment_line (assessment_id);
create index fee_assessment_line_txn on fee_assessment_line (txn_id);

-- The engine only proposes. An overcharge exists when one person claims it with evidence and another approves it.
create table fee_claim (id uuid primary key default gen_random_uuid(), org_id uuid not null, run_id uuid not null, outcome text not null check (outcome in ('overcharge','explained')), reason text not null check (btrim(reason) <> ''), evidence text not null default '' check (outcome <> 'overcharge' or btrim(evidence) <> ''), created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), unique (org_id, run_id, id), foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create table fee_claim_line (org_id uuid not null, claim_id uuid not null, run_id uuid not null, assessment_id bigint not null, primary key (claim_id, assessment_id), foreign key (org_id, run_id, claim_id) references fee_claim (org_id, run_id, id), foreign key (org_id, run_id, assessment_id) references fee_assessment (org_id, run_id, id));
create index fee_claim_line_of on fee_claim_line (assessment_id);
create table fee_claim_decision (claim_id uuid primary key, org_id uuid not null, approved boolean not null, note text not null default '' check (approved or btrim(note) <> ''), decided_by uuid not null, created_at timestamptz not null default now(), foreign key (org_id, claim_id) references fee_claim (org_id, id), foreign key (org_id, decided_by) references membership (org_id, user_id));

create function own_name() returns trigger language plpgsql as $$
begin
  if new.created_by is distinct from current_person() then raise exception 'A record carries the name of the person who makes it' using errcode = 'restrict_violation'; end if;
  return new;
end $$;
create function second_person_fees() returns trigger language plpgsql as $$
declare first uuid; me uuid;
begin
  if tg_table_name = 'fee_contract_approval' then me := new.approved_by; select created_by into first from fee_contract where id = new.contract_id;
  else me := new.decided_by; select created_by into first from fee_claim where id = new.claim_id; end if;
  if me is distinct from current_person() or first is null or first = me then raise exception 'A second person must approve this' using errcode = 'restrict_violation'; end if;
  if tg_table_name = 'fee_contract_approval' then
    if not exists (select 1 from fee_rule where contract_id = new.contract_id) then raise exception 'This contract has no rules' using errcode = 'restrict_violation'; end if;
  end if;
  return new;
end $$;
create trigger second_person before insert on fee_contract_approval for each row execute function second_person_fees();
create trigger second_person before insert on fee_claim_decision for each row execute function second_person_fees();
create function open_contract() returns trigger language plpgsql as $$
begin
  if exists (select 1 from fee_contract_approval where contract_id = new.contract_id) then raise exception 'An approved contract cannot change. Make a new version' using errcode = 'restrict_violation'; end if;
  return new;
end $$;
create trigger open_only before insert on fee_rule for each row execute function open_contract();
-- One charge is claimed once, whatever run it was seen in. A refused claim frees it.
create function claim_once() returns trigger language plpgsql as $$
declare n bigint;
begin
  if exists (select 1 from fee_claim_decision d join added a on a.claim_id = d.claim_id) then raise exception 'This claim is decided' using errcode = 'restrict_violation'; end if;
  if exists (select 1 from added l join fee_claim c on c.id = l.claim_id join fee_assessment a on a.id = l.assessment_id join recon_run r on r.id = a.run_id
      where r.status <> 'finished' or not (a.class = 'proposed overcharge' or (c.outcome = 'explained' and a.class in ('undercharge','VAT difference')))) then raise exception 'Only a proposed overcharge can be claimed' using errcode = 'restrict_violation'; end if;
  select count(*) into n from (select l.txn_id from fee_claim_line f left join fee_claim_decision d on d.claim_id = f.claim_id join fee_assessment_line l on l.assessment_id = f.assessment_id
      where d.approved is distinct from false and l.txn_id in (select x.txn_id from added a join fee_assessment_line x on x.assessment_id = a.assessment_id) group by l.txn_id having count(*) > 1) twice;
  if n > 0 then raise exception '% charges are already in another claim', n using errcode = 'restrict_violation'; end if;
  return null;
end $$;
create trigger claim_once after insert on fee_claim_line referencing new table as added for each statement execute function claim_once();

create or replace function closed_run() returns trigger language plpgsql set enable_nestloop = off as $$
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
  select count(*) into n from recon_match m join (select l.match_id, min(l.txn_id) as txn_id, coalesce(sum(l.amount) filter (where l.side = 'left'), 0) as a, coalesce(sum(l.amount) filter (where l.side = 'right'), 0) as b, count(distinct coalesce(t.currency, s.currency)) as currencies, min(coalesce(t.currency, s.currency)) as currency
      from match_line l left join txn t on t.id = l.txn_id left join settlement s on s.id = l.settlement_id where l.run_id = new.id group by 1) x on x.match_id = m.id
    left join fee_assessment f on f.run_id = new.id and f.level = 'month' and f.txn_id = x.txn_id and m.type = 'service fee'
    where m.run_id = new.id and (x.b - x.a + coalesce(f.actual + f.vat_actual, 0) <> m.difference or x.currencies <> 1 or x.currency <> m.currency);
  if n > 0 or exists (select 1 from recon_match m left join match_line l on l.match_id = m.id where m.run_id = new.id and l.match_id is null) then raise exception 'Control failed: % matches do not balance', n using errcode = 'restrict_violation'; end if;
  -- every charge has one answer, and the answer uses the amounts of the provider's own records
  select count(*) into n from txn t left join txn r on r.replaces_id = t.id and r.org_id = t.org_id left join (select txn_id from fee_assessment_line where run_id = new.id) l on l.txn_id = t.id
    where t.org_id = new.org_id and t.entity_id = new.entity_id and t.side = 'provider' and t.txn_date between new.date_from and new.date_to and r.id is null and l.txn_id is null;
  if n > 0 then raise exception 'Control failed: % charges have no fee check', n using errcode = 'restrict_violation'; end if;
  select count(*) into n from fee_assessment a left join (select l.assessment_id, count(*) as records, sum(t.amount) as gross, sum(f.fee) as fee, sum(f.vat) as vat, min(t.currency) as currency, count(distinct t.currency) as currencies from fee_assessment_line l join txn t on t.id = l.txn_id
      left join (select txn_id, sum(amount) filter (where kind = 'fee') as fee, sum(amount) filter (where kind = 'vat_on_fee') as vat from txn_component where org_id = new.org_id group by 1) f on f.txn_id = t.id where l.run_id = new.id group by 1) x on x.assessment_id = a.id
    where a.run_id = new.id and (x.records is distinct from a.records::bigint or x.currencies <> 1 or x.currency <> a.currency or case when a.level = 'month' then -x.gross <> a.actual + a.vat_actual
      else x.gross <> a.basis or x.fee is distinct from a.actual or (a.vat_actual is not null and x.vat is distinct from a.vat_actual) end);
  if n > 0 then raise exception 'Control failed: % fee checks do not add up', n using errcode = 'restrict_violation'; end if;
  return new;
end $$;

do $$ declare t text; begin
  foreach t in array array['fee_assessment','fee_assessment_line'] loop
    execute format('create trigger open_only after insert on %I referencing new table as added for each statement execute function open_run()', t);
  end loop;
  foreach t in array array['fee_contract','fee_claim','settlement_rule','recon_run'] loop
    execute format('create trigger own_name before insert on %I for each row execute function own_name()', t);
  end loop;
  foreach t in array array['fee_contract','fee_rule','fee_contract_approval','fee_claim','fee_claim_decision'] loop
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
  foreach t in array array['fee_contract','fee_rule','fee_contract_approval','fee_assessment','fee_assessment_line','fee_claim','fee_claim_line','fee_claim_decision'] loop
    execute format('create trigger history before update or delete or truncate on %I for each statement execute function never_change()', t);
    execute format('alter table %I enable row level security', t);
    execute format('create policy own_org on %I using (org_id = current_org()) with check (org_id = current_org())', t);
    execute format('grant select, insert on %I to revenueos_app', t);
  end loop;
  execute format('grant usage on sequence %s to revenueos_app', pg_get_serial_sequence('fee_assessment', 'id'));
end $$;
