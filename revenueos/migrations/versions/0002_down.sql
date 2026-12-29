-- Only possible while no import has used the new parts: an ignored row cannot go back to the old rules.
create or replace function closed_batch() returns trigger language plpgsql as $$ -- the setting of the later version goes too
begin
  if old.status <> 'loading' then raise exception 'This import is closed' using errcode = 'restrict_violation'; end if;
  if new.status = 'finished' and (select row(count(*), count(*) filter (where quality = 'rejected')) from source_row where batch_id = new.id) is distinct from row(new.rows_read::bigint, new.rows_rejected::bigint) then
    raise exception 'The rows stored do not equal the rows read' using errcode = 'restrict_violation'; end if;
  return new;
end $$;
drop table import_mapping;
drop index source_row_fingerprint;
alter table source_row drop column fingerprint, drop constraint source_row_quality_check, add constraint source_row_quality_check check (quality in ('accepted','warned','rejected'));
alter table import_batch drop column rows_ignored, drop column rows_blank, drop column mapping, drop column parser, drop column totals, drop column notes;
alter table data_source drop column entity_id, drop column currency;
