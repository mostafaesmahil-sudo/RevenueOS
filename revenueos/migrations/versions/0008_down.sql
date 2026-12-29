-- Only possible while no ledger line was added: the older program cannot keep them.
do $$ begin
  if exists (select 1 from ledger_entry) or exists (select 1 from data_source where kind = 'ledger') then raise exception 'The general ledger is in use. Restore the backup that was made before the upgrade instead' using errcode = 'restrict_violation'; end if;
end $$;
drop trigger month_open on txn;
drop table period_close_verdict, period_close, account_check_line, account_check, ledger_open, ledger_match_line, ledger_match, ledger_run, ledger_decision_verdict, ledger_decision_line, ledger_decision, ledger_entry, ledger_account;
drop function closed_ledger_run(), open_ledger_run(), month_open(), second_person_books(), period_is_closed(uuid, uuid, date);
alter table data_source drop constraint data_source_kind_check, add constraint data_source_kind_check check (kind in ('pos','provider','bank'));
create or replace function closed_batch() returns trigger language plpgsql set enable_nestloop = off as $$
declare n record; bad text;
begin
  if old.status <> 'loading' then raise exception 'This import is closed' using errcode = 'restrict_violation'; end if;
  if new.status = 'finished' then
    select count(*) as all_rows, count(*) filter (where quality = 'rejected') as rejected, count(*) filter (where quality = 'ignored') as ignored into n from source_row where batch_id = new.id;
    if (n.all_rows, n.rejected, n.ignored) is distinct from (new.rows_read::bigint, new.rows_rejected::bigint, coalesce(new.rows_ignored, 0)::bigint) then
      raise exception 'The rows stored do not equal the rows read' using errcode = 'restrict_violation'; end if;
    if exists (select 1 from source_row s left join txn_source l on l.source_row_id = s.id where s.batch_id = new.id group by s.id, s.quality having count(l.txn_id) <> case when s.quality in ('accepted','warned') then 1 else 0 end) then
      raise exception 'Every accepted row needs one transaction, and the others none' using errcode = 'restrict_violation'; end if;
    select string_agg(coalesce(d.currency, f.key), ', ') into bad from
      (select t.currency, sum(t.amount) as amount from source_row s join txn_source l on l.source_row_id = s.id join txn t on t.id = l.txn_id where s.batch_id = new.id group by 1) d
      full join jsonb_each(coalesce(new.totals, '{}')) f on f.key = d.currency
      where coalesce(d.amount, 0) is distinct from (f.value->>'accepted')::numeric or (f.value->>'read')::numeric is distinct from (f.value->>'accepted')::numeric + (f.value->>'rejected')::numeric + (f.value->>'ignored')::numeric;
    if bad is not null then raise exception 'The amounts stored do not equal the amounts read (%)', bad using errcode = 'restrict_violation'; end if;
  end if;
  return new;
end $$;
