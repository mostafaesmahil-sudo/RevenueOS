alter table settlement add column key text not null default '';
alter table recon_run add column decided jsonb not null default '{}';

-- ------------------------------------------------------------ rates agreed for payments in another currency
create table fx_rate (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, source text not null references currency(code), target text not null references currency(code), rate numeric(18,8) not null check (rate > 0), valid_from date not null, valid_to date check (valid_to >= valid_from),
  document text not null check (btrim(document) <> ''), created_by uuid not null, created_at timestamptz not null default now(), check (source <> target),
  unique (org_id, id), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create table fx_rate_approval (rate_id uuid primary key, org_id uuid not null, approved_by uuid not null, created_at timestamptz not null default now(), foreign key (org_id, rate_id) references fx_rate (org_id, id), foreign key (org_id, approved_by) references membership (org_id, user_id));
-- A deposit and the bank line that paid it in another currency. The difference stays here, and never enters a fee.
create table fx_difference (org_id uuid not null, run_id uuid not null, settlement_id bigint not null, txn_id bigint not null, rate_id uuid not null, amount numeric(20,3) not null check (amount > 0), currency text not null references currency(code), expected numeric(20,3) not null, received numeric(20,3) not null check (received > 0), target text not null references currency(code),
  difference numeric(20,3) generated always as (received - expected) stored, final boolean not null, why text not null check (why <> ''), primary key (run_id, settlement_id), unique (run_id, txn_id), check (currency <> target),
  foreign key (org_id, run_id, settlement_id) references settlement (org_id, run_id, id), foreign key (org_id, txn_id) references txn (org_id, id), foreign key (org_id, rate_id) references fx_rate (org_id, id));

-- ------------------------------------------------------------ cases
create table exception_case (id bigint generated always as identity primary key, org_id uuid not null, entity_id uuid not null, kind text not null, name text not null, currency text not null default '', title text not null check (title <> ''),
  status text not null default 'new' check (status in ('new','investigating','waiting','resolved','reviewed','closed')), priority text not null default 'normal' check (priority in ('low','normal','high')), owner_id uuid, class text, amount numeric(20,3) not null default 0, items int not null default 0, day_from date, day_to date, last_run_id uuid, seen_as_of date,
  resolved_by uuid, resolved_how text check (resolved_how in ('resolve','gone')), created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), unique (org_id, entity_id, name), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, owner_id) references membership (org_id, user_id), foreign key (org_id, created_by) references membership (org_id, user_id), foreign key (org_id, last_run_id) references recon_run (org_id, id),
  check ((status in ('resolved','reviewed','closed')) = (resolved_by is not null)));
create index exception_case_status on exception_case (org_id, status, id);
create table exception_sighting (org_id uuid not null, run_id uuid not null, case_id bigint not null, class text not null, amount numeric(20,3) not null, items int not null check (items > 0), day_from date not null, day_to date not null, primary key (run_id, case_id), unique (org_id, run_id, case_id), foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, case_id) references exception_case (org_id, id));
create index exception_sighting_case on exception_sighting (case_id);
create table exception_line (org_id uuid not null, run_id uuid not null, case_id bigint not null, key text not null, txn_id bigint, day date not null, amount numeric(20,3) not null, sentence text not null, primary key (run_id, case_id, key), foreign key (org_id, run_id, case_id) references exception_sighting (org_id, run_id, case_id), foreign key (org_id, txn_id) references txn (org_id, id));
create table evidence_file (id uuid primary key default gen_random_uuid(), org_id uuid not null, name text not null check (btrim(name) <> ''), size int not null check (size > 0), sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'), content bytea not null check (length(content) = size and encode(sha256(content), 'hex') = sha256), created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));

-- ------------------------------------------------------------ decisions
create table decision (id uuid primary key default gen_random_uuid(), org_id uuid not null, entity_id uuid not null, run_id uuid not null, case_id bigint, kind text not null check (kind in ('manual_match','write_off','exchange','undo')), step int not null check (step in (1,3)), undoes uuid, currency text not null references currency(code), difference numeric(20,3) not null default 0, reason text not null check (btrim(reason) <> ''), created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, id), check ((kind = 'undo') = (undoes is not null)), foreign key (org_id, entity_id) references legal_entity (org_id, id), foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, case_id) references exception_case (org_id, id), foreign key (org_id, undoes) references decision (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create table decision_line (org_id uuid not null, decision_id uuid not null, side text not null check (side in ('left','right')), key text not null, label text not null, amount numeric(20,3) not null check (amount <> 0), primary key (decision_id, key), foreign key (org_id, decision_id) references decision (org_id, id));
create index decision_line_key on decision_line (org_id, key);
create table decision_verdict (decision_id uuid primary key, org_id uuid not null, approved boolean not null, note text not null default '' check (approved or btrim(note) <> ''), decided_by uuid not null, created_at timestamptz not null default now(), foreign key (org_id, decision_id) references decision (org_id, id), foreign key (org_id, decided_by) references membership (org_id, user_id));

create table exception_action (id bigint generated always as identity primary key, org_id uuid not null, case_id bigint not null, kind text not null check (kind in ('found','note','file','assign','priority','decision','investigate','wait','resolve','gone','review','send_back','close','reopen')), status_from text not null default '', status_to text not null default '',
  owner_id uuid, priority text, note text not null default '', file_id uuid, decision_id uuid, run_id uuid, created_by uuid not null, created_at timestamptz not null default now(),
  check (kind not in ('note','resolve','send_back','reopen','gone','decision') or btrim(note) <> ''), check ((kind = 'file') = (file_id is not null)), check ((kind = 'priority') = (priority is not null)), check (kind = 'assign' or owner_id is null), check ((kind = 'decision') = (decision_id is not null)),
  foreign key (org_id, case_id) references exception_case (org_id, id), foreign key (org_id, owner_id) references membership (org_id, user_id), foreign key (org_id, file_id) references evidence_file (org_id, id), foreign key (org_id, decision_id) references decision (org_id, id), foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create index exception_action_case on exception_action (case_id, id);

-- The program may not write a status. It writes an action, and the action moves the case: no change without a name, a time and a history.
create function apply_action() returns trigger language plpgsql security definer set search_path = public, pg_temp as $$
declare k exception_case; target text;
begin
  select * into k from exception_case where id = new.case_id and org_id = new.org_id for update;
  if not found then raise exception 'This case was not found' using errcode = 'restrict_violation'; end if;
  target := case
    when new.kind in ('found','decision') then k.status
    when new.kind in ('note','file','assign','priority') and k.status <> 'closed' then k.status
    when new.kind = 'investigate' and k.status in ('new','waiting') then 'investigating'
    when new.kind = 'wait' and k.status in ('new','investigating') then 'waiting'
    when new.kind in ('resolve','gone') and k.status in ('new','investigating','waiting') then 'resolved'
    when new.kind = 'review' and k.status = 'resolved' then 'reviewed'
    when new.kind = 'send_back' and k.status in ('resolved','reviewed') then 'investigating'
    when new.kind = 'close' and k.status = 'reviewed' then 'closed'
    when new.kind = 'reopen' and k.status in ('resolved','reviewed','closed') then 'investigating' end;
  if target is null then raise exception 'A case that is % cannot take this step: %', k.status, replace(new.kind, '_', ' ') using errcode = 'restrict_violation'; end if;
  if new.kind = 'review' and new.created_by = k.resolved_by then raise exception 'A second person must review this case' using errcode = 'restrict_violation'; end if;
  new.status_from := k.status; new.status_to := target;
  update exception_case set status = target, owner_id = case when new.kind = 'assign' then new.owner_id else owner_id end, priority = coalesce(new.priority, priority),
    resolved_by = case when target in ('new','investigating','waiting') then null when new.kind in ('resolve','gone') then new.created_by else resolved_by end,
    resolved_how = case when target in ('new','investigating','waiting') then null when new.kind in ('resolve','gone') then new.kind else resolved_how end where id = k.id;
  return new;
end $$;
create trigger zz_apply before insert on exception_action for each row execute function apply_action();
create function apply_sighting() returns trigger language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update exception_case k set class = a.class, amount = a.amount, items = a.items, day_from = a.day_from, day_to = a.day_to, last_run_id = a.run_id, seen_as_of = r.as_of from added a join recon_run r on r.id = a.run_id where k.id = a.case_id and k.org_id = a.org_id
    and (k.last_run_id is null or (r.as_of >= k.seen_as_of and r.date_from <= k.day_from and r.date_to >= k.day_to) or (a.day_from <= k.day_from and a.day_to >= k.day_to));  -- a run of a shorter period does not know the whole case
  return null;
end $$;
create trigger apply_sighting after insert on exception_sighting referencing new table as added for each statement execute function apply_sighting();

create function second_person_decisions() returns trigger language plpgsql as $$
declare first uuid; me uuid;
begin
  if tg_table_name = 'fx_rate_approval' then me := new.approved_by; select created_by into first from fx_rate where id = new.rate_id;
  else me := new.decided_by; select created_by into first from decision where id = new.decision_id; end if;
  if me is distinct from current_person() or first is null or first = me then raise exception 'A second person must approve this' using errcode = 'restrict_violation'; end if;
  return new;
end $$;
create trigger second_person before insert on fx_rate_approval for each row execute function second_person_decisions();
create trigger second_person before insert on decision_verdict for each row execute function second_person_decisions();
-- Approved, and not taken back by a later approved decision.
create function decision_stands(d uuid) returns boolean language sql stable as $$
  select exists (select 1 from decision_verdict where decision_id = d and approved) and not exists (select 1 from decision u join decision_verdict v on v.decision_id = u.id and v.approved where u.undoes = d) $$;
-- One record is in one live decision for each step.
create function decide_once() returns trigger language plpgsql as $$
begin
  if exists (select 1 from added a join decision_verdict v on v.decision_id = a.decision_id) then raise exception 'This decision is already made' using errcode = 'restrict_violation'; end if;
  if exists (select 1 from added a join decision d on d.id = a.decision_id join decision_line l on l.org_id = a.org_id and l.key = a.key and l.decision_id <> a.decision_id join decision o on o.id = l.decision_id and o.step = d.step left join decision_verdict v on v.decision_id = o.id
      where v.approved is null or decision_stands(o.id)) then raise exception 'One of these records is already in another decision' using errcode = 'restrict_violation'; end if;
  return null;
end $$;
create trigger decide_once after insert on decision_line referencing new table as added for each statement execute function decide_once();

alter table fx_difference add column decision_id uuid, add foreign key (org_id, decision_id) references decision (org_id, id);
alter table recon_match add column decision_id uuid, add foreign key (org_id, decision_id) references decision (org_id, id), add check ((rule = 'M') = (decision_id is not null));
alter table open_item add column decision_id uuid, add foreign key (org_id, decision_id) references decision (org_id, id), drop constraint open_item_class_check;
alter table open_item add constraint open_item_class_check check (class in ('timing difference','unresolved variance','potential leakage','not card money','confirmed loss')), add check ((class = 'confirmed loss') = (decision_id is not null));

create or replace function closed_run() returns trigger language plpgsql set enable_nestloop = off as $$
declare n bigint;
begin
  if old.status <> 'running' then raise exception 'This run is closed' using errcode = 'restrict_violation'; end if;
  if new.status <> 'finished' then return new; end if;
  with used as (select step, txn_id, sum(amount) as amount from (select m.step, l.txn_id, l.amount from match_line l join recon_match m on m.id = l.match_id where l.run_id = new.id and m.run_id = new.id and l.txn_id is not null union all select step, txn_id, amount from open_item where run_id = new.id and txn_id is not null union all select 3, txn_id, received from fx_difference where run_id = new.id) x group by 1, 2),
       newest as (select t.* from txn t left join txn r on r.replaces_id = t.id and r.org_id = t.org_id where t.entity_id = new.entity_id and t.org_id = new.org_id and r.id is null)
  select count(*) into n from newest t full join used u on u.txn_id = t.id and u.step = case t.side when 'bank' then 3 else 1 end
    where t.id is null or abs(u.amount) > abs(t.amount) or sign(u.amount) <> sign(t.amount) or (t.txn_date between new.date_from and new.date_to and t.amount is distinct from u.amount);
  if n > 0 then raise exception 'Control failed: % records are not fully explained', n using errcode = 'restrict_violation'; end if;
  select count(*) into n from settlement s
    left join (select settlement_id, sum(amount) as amount from (select settlement_id, amount from match_line where run_id = new.id and settlement_id is not null union all select settlement_id, amount from open_item where run_id = new.id and settlement_id is not null union all select settlement_id, amount from fx_difference where run_id = new.id) x group by 1) u on u.settlement_id = s.id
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
  -- what people decided counts only while two of them stand behind it
  select count(*) into n from (select decision_id from recon_match where run_id = new.id and decision_id is not null union all select decision_id from open_item where run_id = new.id and decision_id is not null union all select decision_id from fx_difference where run_id = new.id and decision_id is not null) d where not decision_stands(d.decision_id);
  if n > 0 then raise exception 'Control failed: % decisions are not approved', n using errcode = 'restrict_violation'; end if;
  select count(*) into n from fx_difference x join settlement s on s.id = x.settlement_id join txn t on t.id = x.txn_id join fx_rate f on f.id = x.rate_id join currency k on k.code = x.target left join fx_rate_approval a on a.rate_id = f.id
    where x.run_id = new.id and (a.rate_id is null or t.side <> 'bank' or (x.currency, x.target) is distinct from (f.source, f.target) or (s.currency, t.currency) is distinct from (x.currency, x.target) or x.expected <> round(x.amount * f.rate, k.places));
  if n > 0 then raise exception 'Control failed: % exchange differences do not add up', n using errcode = 'restrict_violation'; end if;
  return new;
end $$;

do $$ declare t text; begin
  foreach t in array array['fx_difference','exception_sighting','exception_line'] loop
    execute format('create trigger open_only after insert on %I referencing new table as added for each statement execute function open_run()', t);
  end loop;
  foreach t in array array['fx_rate','decision','exception_case','exception_action','evidence_file'] loop
    execute format('create trigger own_name before insert on %I for each row execute function own_name()', t);
  end loop;
  foreach t in array array['fx_rate','fx_rate_approval','decision','decision_verdict'] loop
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
  foreach t in array array['fx_rate','fx_rate_approval','fx_difference','exception_sighting','exception_line','exception_action','evidence_file','decision','decision_line','decision_verdict'] loop
    execute format('create trigger history before update or delete or truncate on %I for each statement execute function never_change()', t);
    execute format('grant insert on %I to revenueos_app', t);
  end loop;
  foreach t in array array['fx_rate','fx_rate_approval','fx_difference','exception_case','exception_sighting','exception_line','exception_action','evidence_file','decision','decision_line','decision_verdict'] loop
    execute format('alter table %I enable row level security', t);
    execute format('create policy own_org on %I using (org_id = current_org()) with check (org_id = current_org())', t);
    execute format('grant select on %I to revenueos_app', t);
  end loop;
end $$;
grant insert (org_id, entity_id, kind, name, currency, title, priority, created_by) on exception_case to revenueos_app;
revoke all on function apply_action(), apply_sighting() from public;
