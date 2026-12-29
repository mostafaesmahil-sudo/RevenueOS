do $$ begin if exists (select 1 from import_batch where status = 'taken back') then raise exception 'A file was taken back, and the version before cannot show that'; end if; end $$;
do $$ declare f text; a text; b text; begin
  foreach f in array array['closed_run', 'closed_ledger_run'] loop
    b := pg_get_functiondef(f::regproc);
    a := b;
    b := replace(b, 'where t.entity_id = new.entity_id and t.org_id = new.org_id and r.id is null and not t.void', 'where t.entity_id = new.entity_id and t.org_id = new.org_id and r.id is null');
    b := replace(b, 'where not t.void and t.org_id = new.org_id and t.entity_id = new.entity_id and t.side = ''provider''', 'where t.org_id = new.org_id and t.entity_id = new.entity_id and t.side = ''provider''');
    b := replace(b, 'from ledger_entry e where not e.void and e.org_id = new.org_id', 'from ledger_entry e where e.org_id = new.org_id');
    b := replace(b, 'from txn t where not t.void and t.org_id = new.org_id and t.side = ''bank''', 'from txn t where t.org_id = new.org_id and t.side = ''bank''');
    if a = b then raise exception 'The control % was not changed', f; end if;
    execute b;
  end loop;
end $$;
drop function take_back(uuid, text);
drop trigger taken_back on import_batch;
drop trigger closed on import_batch;
create trigger closed before update on import_batch for each row execute function closed_batch();
drop function only_taking_back();
create or replace function never_change() returns trigger language plpgsql as $$ begin raise exception '% keeps its history: records are added, never changed or deleted', tg_table_name using errcode = 'restrict_violation'; end $$;
drop function taking_back(oid);
drop index import_once;
create unique index import_once on import_batch (org_id, source_id, sha256) where status <> 'failed';
alter table import_batch drop column taken_back_at, drop column taken_back_by, drop column taken_back_why, drop constraint import_batch_status_check, add constraint import_batch_status_check check (status in ('loading', 'finished', 'failed'));
alter table ledger_entry drop column void;
alter table txn drop column void;
drop function count_again(text);
drop function ai_mode_set(text);
alter table organization drop column ai_mode;
