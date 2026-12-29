do $$ begin
  if exists (select 1 from run_choice) then raise exception 'People chose which run counts, and the older program cannot keep that. Restore the backup that was made before the upgrade instead' using errcode = 'restrict_violation'; end if;
end $$;
drop trigger printed on audit_log;
drop function audit_check(), audit_seal_now(), audit_printed(), print_of(audit_log);
drop table audit_seal, audit_print, run_check, run_choice;
drop function choice_possible(), counts_since(uuid);
do $$ begin  -- an older program would show everything to everybody
  if exists (select 1 from membership where not all_companies) then raise exception 'Some people see only their companies, and the older program cannot keep that. Give them every company first' using errcode = 'restrict_violation'; end if;
end $$;
do $$ declare p record; a text; b text; begin
  for p in select tablename, policyname from pg_policies where schemaname = 'public' and policyname = 'own_company' loop execute format('drop policy %I on %I', p.policyname, p.tablename); end loop;
  a := pg_get_functiondef('take_back'::regproc);
  b := replace(a, 'if my_companies() is not null and not coalesce(b.companies, array[b.entity]) <@ my_companies() then raise exception ''This file also holds rows of a company that you do not work for'' using errcode = ''restrict_violation''; end if;
  if coalesce(btrim(why)', 'if coalesce(btrim(why)');
  if a = b then raise exception 'take_back was not changed'; end if;
  execute b;
end $$;
alter function needs_source() security invoker reset search_path;
drop index exception_action_file;
drop function person_companies(uuid, boolean, uuid[]), all_branches(), all_terminals(), kind_of_file(uuid), works_for(uuid, uuid), sees_all(), my_companies(), companies_of(uuid);
drop table membership_entity;
alter table membership drop column all_companies;
alter table import_batch drop column companies;
alter table source_row drop column entity_id;
drop trigger open_month on decision_line;
drop trigger open_month on fee_claim_line;
drop trigger open_month on ledger_decision_line;
drop trigger open_month on decision;
drop trigger open_month on decision_verdict;
drop trigger open_month on fee_claim_decision;
drop trigger open_month on ledger_decision_verdict;
drop function decision_in_open_month(), approval_in_open_month(), must_be_open(uuid, uuid, date[]), decision_months(uuid), claim_months(uuid), ledger_decision_month(uuid), closed_at(uuid, uuid, date, date, timestamptz);
