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
alter table open_item drop column decision_id, drop constraint open_item_class_check;
alter table open_item add constraint open_item_class_check check (class in ('timing difference','unresolved variance','potential leakage','not card money'));
alter table recon_match drop column decision_id;
alter table fx_difference drop column decision_id;
drop table exception_action, decision_verdict, decision_line, decision, evidence_file, exception_line, exception_sighting, exception_case, fx_difference, fx_rate_approval, fx_rate;
drop function decide_once(), decision_stands(uuid), second_person_decisions(), apply_sighting(), apply_action();
alter table recon_run drop column decided;
alter table settlement drop column key;
