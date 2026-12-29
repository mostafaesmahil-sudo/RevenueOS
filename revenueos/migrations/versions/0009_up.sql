-- off: nobody can use one. local: only a model on this same computer. any: also a service outside, over a safe connection.
alter table organization add column ai_mode text not null default 'off' check (ai_mode in ('off', 'local', 'any'));
create function ai_mode_set(m text) returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not is_admin() then raise exception 'Only an administrator can do this' using errcode = 'restrict_violation'; end if;
  update organization set ai_mode = m where id = current_org();
end $$;
revoke all on function ai_mode_set(text) from public;
grant execute on function ai_mode_set(text) to revenueos_app;

-- After many rows arrive, the database counts them at once. Without it, it still believes the tables are small and reads them in the slowest way.
create function count_again(what text) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare t text;
begin
  foreach t in array case what when 'files' then array['import_batch', 'source_row', 'txn', 'txn_source', 'txn_component', 'ledger_entry']
      when 'runs' then array['recon_match', 'match_line', 'open_item', 'finding', 'settlement', 'settlement_line', 'fee_assessment']
      when 'books' then array['ledger_match', 'ledger_match_line', 'ledger_open', 'account_check_line'] end loop
    execute format('analyze %I', t);
  end loop;
end $$;
revoke all on function count_again(text) from public;
grant execute on function count_again(text) to revenueos_app;

-- A file added by mistake can be taken back. Nothing is deleted: its rows and its records stay, marked as not used, and earlier runs still show them. New work leaves them out.
alter table txn add column void boolean not null default false;
alter table ledger_entry add column void boolean not null default false;
alter table import_batch add column taken_back_at timestamptz, add column taken_back_by uuid, add column taken_back_why text, drop constraint import_batch_status_check,
  add constraint import_batch_status_check check (status in ('loading', 'finished', 'failed', 'taken back')),
  add foreign key (org_id, taken_back_by) references membership (org_id, user_id), add check ((status = 'taken back') = (taken_back_at is not null and taken_back_by is not null and coalesce(btrim(taken_back_why), '') <> ''));
drop index import_once;
create unique index import_once on import_batch (org_id, source_id, sha256) where status not in ('failed', 'taken back');
create function taking_back(t oid) returns boolean language sql stable as $$ select coalesce(current_setting('revenueos.taking_back', true), '') <> '' and pg_get_userbyid((select relowner from pg_class where oid = t)) = current_user $$;
create or replace function never_change() returns trigger language plpgsql as $$ begin
  if tg_op = 'UPDATE' and tg_table_name in ('txn', 'ledger_entry') and taking_back(tg_relid) then return null; end if;
  raise exception '% keeps its history: records are added, never changed or deleted', tg_table_name using errcode = 'restrict_violation'; end $$;
create function only_taking_back() returns trigger language plpgsql as $$ begin
  if old.status <> 'finished' or not taking_back(tg_relid) then raise exception 'This import is closed' using errcode = 'restrict_violation'; end if;
  return new; end $$;
drop trigger closed on import_batch;
create trigger closed before update on import_batch for each row when (new.status <> 'taken back') execute function closed_batch();
create trigger taken_back before update on import_batch for each row when (new.status = 'taken back') execute function only_taking_back();
create function take_back(batch uuid, why text) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare b record; m date;
begin
  select i.*, coalesce(s.entity_id, k.entity_id) as entity into b from import_batch i join data_source s on s.id = i.source_id left join bank_account k on k.id = s.bank_account_id where i.id = batch and i.org_id = current_org() for update of i;
  if b.id is null or b.status <> 'finished' then raise exception 'Only a finished file can be taken back' using errcode = 'restrict_violation'; end if;
  if coalesce(btrim(why), '') = '' then raise exception 'Write why this file is taken back' using errcode = 'restrict_violation'; end if;
  select x.d into m from (select distinct t.entity_id as e, date_trunc('month', t.txn_date)::date as d from source_row r join txn_source l on l.source_row_id = r.id join txn t on t.id = l.txn_id where r.batch_id = batch
    union select distinct x.entity_id, date_trunc('month', x.entry_date)::date from source_row r join ledger_entry x on x.source_row_id = r.id where r.batch_id = batch) x where x.e is not null and period_is_closed(b.org_id, x.e, x.d) limit 1;
  if m is not null then raise exception 'The month % is closed. Two people can open it again first', to_char(m, 'YYYY-MM') using errcode = 'restrict_violation'; end if;
  if exists (select 1 from source_row r join source_row o on left(o.fingerprint, 32) = left(r.fingerprint, 32) and o.fingerprint <> '' and o.batch_id <> batch and 'already_imported' = any(o.reasons) join import_batch n on n.id = o.batch_id and n.status = 'finished' and n.source_id = b.source_id and n.created_at > b.created_at
      where r.batch_id = batch and r.fingerprint <> '' and r.quality in ('accepted', 'warned')) then
    raise exception 'A later file repeats rows of this one, and they were counted here. Take the later file back first' using errcode = 'restrict_violation'; end if;
  perform set_config('revenueos.taking_back', batch::text, true);
  update txn t set void = true from source_row r join txn_source l on l.source_row_id = r.id where r.batch_id = batch and t.id = l.txn_id;
  update ledger_entry x set void = true from source_row r where r.batch_id = batch and x.source_row_id = r.id;
  update import_batch set status = 'taken back', taken_back_at = clock_timestamp(), taken_back_by = current_person(), taken_back_why = btrim(why) where id = batch;
  perform set_config('revenueos.taking_back', '', true);
end $$;
revoke all on function take_back(uuid, text), taking_back(oid) from public;
grant execute on function take_back(uuid, text), taking_back(oid) to revenueos_app;
do $$ declare f text; a text; b text; begin
  foreach f in array array['closed_run', 'closed_ledger_run'] loop
    b := pg_get_functiondef(f::regproc);
    a := b;
    b := replace(b, 'where t.entity_id = new.entity_id and t.org_id = new.org_id and r.id is null', 'where t.entity_id = new.entity_id and t.org_id = new.org_id and r.id is null and not t.void');
    b := replace(b, 'where t.org_id = new.org_id and t.entity_id = new.entity_id and t.side = ''provider''', 'where not t.void and t.org_id = new.org_id and t.entity_id = new.entity_id and t.side = ''provider''');
    b := replace(b, 'from ledger_entry e where e.org_id = new.org_id', 'from ledger_entry e where not e.void and e.org_id = new.org_id');
    b := replace(b, 'from txn t where t.org_id = new.org_id and t.side = ''bank''', 'from txn t where not t.void and t.org_id = new.org_id and t.side = ''bank''');
    if a = b then raise exception 'The control % was not changed', f; end if;
    execute b;
  end loop;
end $$;
