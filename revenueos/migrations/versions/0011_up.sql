-- ------------------------------------------------------------ a closed month takes no decision
-- A loss belongs to the month of every record in it. A match belongs to the month of its latest record: that is when the money was explained.
create function decision_months(d uuid) returns setof date language sql stable as $$
  with o as (select coalesce(b.id, a.id) as id, coalesce(b.kind, a.kind) as kind, coalesce(b.run_id, a.run_id) as run_id from decision a left join decision b on b.id = a.undoes where a.id = d),
       days as (select o.kind, coalesce(t.txn_date, s.due) as day from o join decision_line l on l.decision_id = o.id left join txn t on l.key like 't|%' and t.id = case when l.key like 't|%' then substr(l.key, 3)::bigint end left join settlement s on l.key like 's|%' and s.run_id = o.run_id and s.key = substr(l.key, 3))
  select distinct date_trunc('month', day)::date from days where kind = 'write_off' and day is not null union select date_trunc('month', max(day))::date from days where kind <> 'write_off' having max(day) is not null $$;
create function claim_months(k uuid) returns setof date language sql stable as $$
  select distinct date_trunc('month', t.txn_date)::date from fee_claim_line c join fee_assessment_line l on l.assessment_id = c.assessment_id join txn t on t.id = l.txn_id where c.claim_id = k $$;
create function ledger_decision_month(d uuid) returns date language sql stable as $$
  select date_trunc('month', max(coalesce(e.entry_date, t.txn_date)))::date from ledger_decision_line l left join ledger_entry e on e.id = l.entry_id left join txn t on t.id = l.txn_id where l.decision_id = d $$;

-- The same lock as closing: a decision and a closing wait for each other, and the second one sees the first.
create function must_be_open(o uuid, e uuid, months date[]) returns void language plpgsql as $$
declare m date;
begin
  perform pg_advisory_xact_lock_shared(hashtext('close ' || e));
  select x into m from unnest(months) x where period_is_closed(o, e, x) order by x limit 1;
  if m is not null then raise exception 'The month % is closed. Two people can open it again, or record the correction in the next open month', to_char(m, 'YYYY-MM') using errcode = 'restrict_violation'; end if;
end $$;
create function decision_in_open_month() returns trigger language plpgsql as $$
declare r record;
begin
  if tg_table_name = 'decision_line' then
    for r in select d.id, d.org_id, d.entity_id from decision d where d.id in (select decision_id from added) loop perform must_be_open(r.org_id, r.entity_id, array(select decision_months(r.id))); end loop;
  elsif tg_table_name = 'fee_claim_line' then
    for r in select k.id, k.org_id, n.entity_id from fee_claim k join recon_run n on n.id = k.run_id where k.id in (select claim_id from added) loop perform must_be_open(r.org_id, r.entity_id, array(select claim_months(r.id))); end loop;
  else
    for r in select d.id, d.org_id, a.entity_id from ledger_decision d join ledger_account a on a.id = d.ledger_account_id where d.id in (select decision_id from added) loop perform must_be_open(r.org_id, r.entity_id, array[ledger_decision_month(r.id)]); end loop;
  end if;
  return null;
end $$;
create trigger open_month after insert on decision_line referencing new table as added for each statement execute function decision_in_open_month();
create trigger open_month after insert on fee_claim_line referencing new table as added for each statement execute function decision_in_open_month();
create trigger open_month after insert on ledger_decision_line referencing new table as added for each statement execute function decision_in_open_month();
-- Taking a decision back has no lines of its own, and an approval changes the month as much as the proposal. A refusal changes nothing, so it stays possible.
create function approval_in_open_month() returns trigger language plpgsql as $$
declare r record;
begin
  if tg_table_name = 'decision' then select new.org_id, new.entity_id, array(select decision_months(new.id)) as months into r;
  elsif tg_table_name = 'decision_verdict' then select d.org_id, d.entity_id, array(select decision_months(d.id)) as months into r from decision d where d.id = new.decision_id;
  elsif tg_table_name = 'fee_claim_decision' then select k.org_id, n.entity_id, array(select claim_months(k.id)) as months into r from fee_claim k join recon_run n on n.id = k.run_id where k.id = new.claim_id;
  else select d.org_id, a.entity_id, array[ledger_decision_month(d.id)] as months into r from ledger_decision d join ledger_account a on a.id = d.ledger_account_id where d.id = new.decision_id; end if;
  if r.entity_id is null then raise exception 'This decision was not found' using errcode = 'restrict_violation'; end if;
  perform must_be_open(r.org_id, r.entity_id, r.months);
  return null;
end $$;
create trigger open_month after insert on decision for each row when (new.kind = 'undo') execute function approval_in_open_month();
create trigger open_month after insert on decision_verdict for each row when (new.approved) execute function approval_in_open_month();
create trigger open_month after insert on fee_claim_decision for each row when (new.approved) execute function approval_in_open_month();
create trigger open_month after insert on ledger_decision_verdict for each row when (new.approved) execute function approval_in_open_month();
-- Was one of the months of these days closed at that moment? A note or a file that came later says so.
create function closed_at(o uuid, e uuid, a date, b date, moment timestamptz) returns boolean language sql stable as $$
  select coalesce(bool_or(coalesce((select p.kind = 'close' from period_close p join period_close_verdict v on v.close_id = p.id and v.approved where p.org_id = o and p.entity_id = e and p.month = m::date and v.created_at < moment order by v.created_at desc limit 1), false)), false) from generate_series(date_trunc('month', a), b, interval '1 month') m $$;
revoke all on function decision_months(uuid), claim_months(uuid), ledger_decision_month(uuid), must_be_open(uuid, uuid, date[]), decision_in_open_month(), approval_in_open_month(), closed_at(uuid, uuid, date, date, timestamptz) from public;
grant execute on function decision_months(uuid), claim_months(uuid), ledger_decision_month(uuid), must_be_open(uuid, uuid, date[]), closed_at(uuid, uuid, date, date, timestamptz) to revenueos_app;

-- ------------------------------------------------------------ access by company
-- Everybody keeps every company until an administrator chooses. An administrator always sees all of them.
alter table membership add column all_companies boolean not null default true;
create table membership_entity (org_id uuid not null, user_id uuid not null, entity_id uuid not null, created_at timestamptz not null default now(), primary key (org_id, user_id, entity_id),
  foreign key (org_id, user_id) references membership (org_id, user_id) on delete cascade, foreign key (org_id, entity_id) references legal_entity (org_id, id));
alter table membership_entity enable row level security;
create policy own_org on membership_entity using (org_id = current_org()) with check (org_id = current_org());
create trigger audit after insert or update or delete on membership_entity for each row execute function audit_row();
grant select on membership_entity to revenueos_app;
-- null: every company
create function companies_of(who uuid) returns uuid[] language sql stable security definer set search_path = public, pg_temp as $$
  select coalesce((select case when m.role = 'admin' or m.all_companies then array[null::uuid] else array(select e.entity_id from membership_entity e where e.org_id = m.org_id and e.user_id = m.user_id) end from membership m where m.org_id = current_org() and m.user_id = who), '{}') $$;
create function my_companies() returns uuid[] language sql stable security definer set search_path = public, pg_temp as $$
  select case when array_position(c, null) is null then c end from companies_of(current_person()) c $$;
-- The rules below ask this first. As a plain yes or no it does not mislead the planner about how many rows are left; 'is null' did, and a run of 100,000 sales stopped moving.
create function sees_all() returns boolean language sql stable security definer set search_path = public, pg_temp as $$ select my_companies() is null $$;
create function works_for(who uuid, e uuid) returns boolean language sql stable security definer set search_path = public, pg_temp as $$
  select e = any(c) is true or array_position(c, null) is not null from companies_of(who) c $$;
create function person_companies(who uuid, everything boolean, ids uuid[]) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare r text;
begin
  perform 1 from organization where id = current_org() for no key update;
  if not is_admin() then raise exception 'Only an administrator can do this' using errcode = 'restrict_violation'; end if;
  select role into r from membership where org_id = current_org() and user_id = who;
  if r is null then raise exception 'This person was not found' using errcode = 'restrict_violation'; end if;
  if r = 'admin' and not everything then raise exception 'An administrator always sees every company' using errcode = 'restrict_violation'; end if;
  if not everything and coalesce(cardinality(ids), 0) = 0 then raise exception 'Choose at least one company' using errcode = 'restrict_violation'; end if;
  if everything then ids := '{}'; end if;
  if exists (select 1 from unnest(ids) i where not exists (select 1 from legal_entity e where e.id = i and e.org_id = current_org())) then raise exception 'This company was not found' using errcode = 'restrict_violation'; end if;
  update membership set all_companies = everything where org_id = current_org() and user_id = who and all_companies <> everything;
  delete from membership_entity where org_id = current_org() and user_id = who and entity_id <> all(ids);
  insert into membership_entity(org_id, user_id, entity_id) select current_org(), who, i from (select distinct unnest(ids) as i) x on conflict do nothing;
end $$;

-- A file can hold rows of several companies: the branch of a row says which one.
alter table import_batch add column companies uuid[];
alter table import_batch disable trigger user;
update import_batch b set companies = x.companies from (select i.id, array(select distinct c from (select coalesce(s.entity_id, k.entity_id) as c union select t.entity_id from source_row r join txn_source l on l.source_row_id = r.id join txn t on t.id = l.txn_id where r.batch_id = i.id) y where c is not null) as companies
  from import_batch i join data_source s on s.id = i.source_id left join bank_account k on k.id = s.bank_account_id where i.status <> 'loading') x where x.id = b.id;
alter table import_batch enable trigger user;
grant update (companies) on import_batch to revenueos_app;
-- Every row of a file says its company, written when it is stored. A row without a record belongs to the company of its source.
alter table source_row add column entity_id uuid;
alter table source_row disable trigger user;
update source_row r set entity_id = coalesce((select t.entity_id from txn_source l join txn t on t.id = l.txn_id where l.source_row_id = r.id limit 1), (select coalesce(s.entity_id, k.entity_id) from import_batch b join data_source s on s.id = b.source_id left join bank_account k on k.id = s.bank_account_id where b.id = r.batch_id));
alter table source_row enable trigger user;
create function kind_of_file(i uuid) returns text language sql stable security definer set search_path = public, pg_temp as $$ select s.kind from import_batch b join data_source s on s.id = b.source_id where b.id = i and b.org_id = current_org() $$;
-- The names of all branches and terminals. A row of a company that the person does not work for must be refused, never given to another company.
create function all_branches() returns table (id uuid, entity_id uuid, code text, name text) language sql stable security definer set search_path = public, pg_temp as $$ select b.id, b.entity_id, b.code, b.name from branch b where b.active and b.org_id = current_org() $$;
create function all_terminals() returns table (id uuid, provider_id uuid, branch_id uuid, entity_id uuid, code text) language sql stable security definer set search_path = public, pg_temp as $$ select t.id, t.provider_id, t.branch_id, b.entity_id, t.code from terminal t join branch b on b.id = t.branch_id where t.active and t.org_id = current_org() $$;

-- One more rule on every table that belongs to a company. It is asked once for each question, so a person who sees everything pays almost nothing.
do $$ declare t text; x text[]; every text := '((select sees_all()) or '; begin
  foreach t in array array['branch','bank_account','settlement_rule','recon_run','fee_contract','fx_rate','exception_case','decision','ledger_account','ledger_entry','ledger_run','account_check','period_close','txn'] loop
    execute format('create policy own_company on %I as restrictive using (%s entity_id = any((select my_companies())::uuid[])))', t, every);
  end loop;
  execute format('create policy own_company on legal_entity as restrictive using (%s id = any((select my_companies())::uuid[])))', every);
  execute format('create policy own_company on data_source as restrictive using (%s entity_id = any((select my_companies())::uuid[]) or exists (select 1 from bank_account k where k.id = bank_account_id)))', every);
  execute format('create policy own_company on import_batch as restrictive using (%s companies && (select my_companies()) or exists (select 1 from data_source s where s.id = source_id)))', every);
  foreach x slice 1 in array array[['terminal','branch_id','branch'],['import_mapping','source_id','data_source'],['settlement_rule_approval','rule_id','settlement_rule'],['fee_rule','contract_id','fee_contract'],['fee_contract_approval','contract_id','fee_contract'],['fee_claim_decision','claim_id','fee_claim'],['fx_rate_approval','rate_id','fx_rate'],
      ['decision_line','decision_id','decision'],['decision_verdict','decision_id','decision'],['exception_action','case_id','exception_case'],['ledger_decision','ledger_account_id','ledger_account'],['ledger_decision_line','decision_id','ledger_decision'],['ledger_decision_verdict','decision_id','ledger_decision'],
      ['ledger_match','run_id','ledger_run'],['ledger_match_line','run_id','ledger_run'],['ledger_open','run_id','ledger_run'],['account_check_line','check_id','account_check'],['period_close_verdict','close_id','period_close'],
      ['settlement','run_id','recon_run'],['settlement_line','run_id','recon_run'],['recon_match','run_id','recon_run'],['match_line','run_id','recon_run'],['finding','run_id','recon_run'],['open_item','run_id','recon_run'],['fee_assessment','run_id','recon_run'],['fee_assessment_line','run_id','recon_run'],['fee_claim','run_id','recon_run'],['fee_claim_line','run_id','recon_run'],['fx_difference','run_id','recon_run'],['exception_sighting','run_id','recon_run'],['exception_line','run_id','recon_run']] loop
    execute format('create policy own_company on %I as restrictive using (%s %I in (select id from %I)))', x[1], every, x[2], x[3]);
  end loop;
  foreach t in array array['txn_component','txn_source'] loop execute format('create policy own_company on %I as restrictive using (%s exists (select 1 from txn t where t.id = txn_id)))', t, every); end loop;
  execute format('create policy own_company on source_row as restrictive using (%s entity_id = any((select my_companies())::uuid[])))', every);
  execute format('create policy own_company on evidence_file as restrictive for select using (%s exists (select 1 from exception_action a where a.file_id = evidence_file.id)))', every);
  -- the history keeps whole records, so a person sees the lines of their companies and their own
  execute format('create policy own_company on audit_log as restrictive for select using (%s user_id = current_person() or coalesce(after, before)->>''entity_id'' = any((select my_companies())::text[]) or (record = ''legal_entity'' and record_id = any((select my_companies())::text[]))))', every);
end $$;
-- Asked once for each new record. It only looks whether the original row is there, so it need not ask who the person is.
alter function needs_source() security definer set search_path = public, pg_temp;
create index exception_action_file on exception_action (file_id) where file_id is not null;
do $$ declare a text; b text; begin
  a := pg_get_functiondef('take_back'::regproc);
  b := replace(a, 'if coalesce(btrim(why)', 'if my_companies() is not null and not coalesce(b.companies, array[b.entity]) <@ my_companies() then raise exception ''This file also holds rows of a company that you do not work for'' using errcode = ''restrict_violation''; end if;
  if coalesce(btrim(why)');
  if a = b then raise exception 'take_back was not changed'; end if;
  execute b;
end $$;
revoke all on function companies_of(uuid), my_companies(), sees_all(), works_for(uuid, uuid), person_companies(uuid, boolean, uuid[]), all_branches(), all_terminals(), kind_of_file(uuid) from public;
grant execute on function my_companies(), sees_all(), works_for(uuid, uuid), person_companies(uuid, boolean, uuid[]), all_branches(), all_terminals(), kind_of_file(uuid) to revenueos_app;

-- ------------------------------------------------------------ which run counts
-- The newest run of the same days counts. A person can choose an older one, with a reason, and a later run replaces it again.
create table run_choice (id uuid primary key default gen_random_uuid(), org_id uuid not null, run_id uuid not null, reason text not null check (btrim(reason) <> ''), created_by uuid not null, created_at timestamptz not null default clock_timestamp(),
  unique (org_id, id), foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create index run_choice_of on run_choice (run_id);
create function counts_since(r uuid) returns timestamptz language sql stable as $$
  select greatest(n.created_at, (select max(c.created_at) from run_choice c where c.run_id = n.id)) from recon_run n where n.id = r $$;
create function choice_possible() returns trigger language plpgsql as $$
declare r recon_run;
begin
  select * into r from recon_run where id = new.run_id;
  if r.id is null or r.status <> 'finished' or r.cleared_at is not null then raise exception 'Only a finished run with its details can count' using errcode = 'restrict_violation'; end if;
  perform must_be_open(r.org_id, r.entity_id, array(select m::date from generate_series(date_trunc('month', r.date_from), r.date_to, interval '1 month') m));
  return new;
end $$;
create trigger possible before insert on run_choice for each row execute function choice_possible();

-- ------------------------------------------------------------ a run calculated again
create table run_check (id uuid primary key default gen_random_uuid(), org_id uuid not null, run_id uuid not null, answer text not null check (answer in ('same','different','older')), engine text not null, places jsonb not null default '[]', created_by uuid not null, created_at timestamptz not null default clock_timestamp(),
  unique (org_id, id), foreign key (org_id, run_id) references recon_run (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
create index run_check_of on run_check (run_id);

-- ------------------------------------------------------------ a history that shows when it was changed
-- Every line of the history gets a fingerprint in another table at the same moment. Seals join the fingerprints into a chain, so the newest seal, kept outside, proves all of them.
create table audit_print (audit_id bigint primary key, org_id uuid not null references organization, print text not null, seal_id uuid);
create index audit_print_open on audit_print (org_id, audit_id) where seal_id is null;
create index audit_print_seal on audit_print (seal_id);
create table audit_seal (id uuid primary key default gen_random_uuid(), org_id uuid not null references organization, no int not null, lines bigint not null check (lines > 0), before text not null, print text not null, created_by uuid, created_at timestamptz not null default clock_timestamp(), unique (org_id, id), unique (org_id, no));
create function print_of(a audit_log) returns text language sql stable as $$
  select encode(sha256(convert_to(jsonb_build_array(a.id, a.org_id, a.user_id, to_char(a.at at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'), a.action, a.record, a.record_id, a.before, a.after)::text, 'UTF8')), 'hex') $$;
create function audit_printed() returns trigger language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if new.org_id is not null then insert into audit_print(audit_id, org_id, print) values (new.id, new.org_id, print_of(new)); end if;
  return null;
end $$;
insert into audit_print(audit_id, org_id, print) select a.id, a.org_id, print_of(a) from audit_log a where a.org_id is not null;
create trigger printed after insert on audit_log for each row execute function audit_printed();
create function audit_seal_now() returns text language plpgsql security definer set search_path = public, pg_temp as $$
declare o uuid := current_org(); s audit_seal; i uuid := gen_random_uuid(); n bigint; p text;
begin
  perform pg_advisory_xact_lock(hashtextextended('seal/' || o, 0));
  select * into s from audit_seal where org_id = o order by no desc limit 1;
  update audit_print set seal_id = i where org_id = o and seal_id is null;
  get diagnostics n = row_count;
  if n = 0 then return s.print; end if;
  select encode(sha256(convert_to(coalesce(s.print, '') || string_agg(audit_id || ':' || print, ',' order by audit_id), 'UTF8')), 'hex') into p from audit_print where seal_id = i;
  insert into audit_seal(id, org_id, no, lines, before, print, created_by) values (i, o, coalesce(s.no, 0) + 1, n, coalesce(s.print, ''), p, current_person());
  return p;
end $$;
-- Only looks. what: a line that was changed, removed, or written without its fingerprint, or a seal that no longer fits.
create function audit_check() returns table (what text, line bigint) language sql stable security definer set search_path = public, pg_temp as $$
  with a as (select id, print_of(l) as print from audit_log l where org_id = current_org()), p as (select audit_id, print from audit_print where org_id = current_org()),
       s as (select z.*, lag(z.print, 1, '') over (order by z.no) as really_before, lag(z.no, 1, 0) over (order by z.no) as no_before from audit_seal z where z.org_id = current_org()),
       x as (select seal_id, count(*) as n, string_agg(audit_id || ':' || print, ',' order by audit_id) as all_ from audit_print where org_id = current_org() group by 1)
  select case when p.audit_id is null then 'added' when a.id is null then 'removed' else 'changed' end, coalesce(a.id, p.audit_id) from a full join p on p.audit_id = a.id where a.print is distinct from p.print
  union all select 'seal', s.no from s left join x on x.seal_id = s.id where s.before <> s.really_before or s.no <> s.no_before + 1 or x.n is distinct from s.lines or s.print <> encode(sha256(convert_to(s.before || coalesce(x.all_, ''), 'UTF8')), 'hex')
  union all select 'seal', 0 from x where x.seal_id is not null and not exists (select 1 from s where s.id = x.seal_id) $$;

do $$ declare t text; begin
  foreach t in array array['run_choice','run_check'] loop
    execute format('create trigger own_name before insert on %I for each row execute function own_name()', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
    execute format('create trigger history before update or delete or truncate on %I for each statement execute function never_change()', t);
    execute format('create policy own_company on %I as restrictive using (((select sees_all()) or run_id in (select id from recon_run)))', t);
    execute format('grant select, insert on %I to revenueos_app', t);
  end loop;
  foreach t in array array['run_choice','run_check','audit_print','audit_seal'] loop
    execute format('alter table %I enable row level security', t);
    execute format('create policy own_org on %I using (org_id = current_org()) with check (org_id = current_org())', t);
  end loop;
end $$;
grant select on audit_print, audit_seal to revenueos_app;
revoke all on function counts_since(uuid), choice_possible(), print_of(audit_log), audit_printed(), audit_seal_now(), audit_check() from public;
grant execute on function counts_since(uuid), audit_seal_now(), audit_check() to revenueos_app;
