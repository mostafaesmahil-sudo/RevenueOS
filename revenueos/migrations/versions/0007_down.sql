-- Not possible when the new form is in use: the older program would not find rows again, and would count them twice.
do $$ begin
  if exists (select 1 from import_batch where titles is not null) or exists (select 1 from recon_run where cleared_at is not null) or exists (select 1 from provider where kind = 'gateway') or exists (select 1 from channel_code) then
    raise exception 'Files were added with the newer version. Restore the backup that was made before the upgrade instead' using errcode = 'restrict_violation'; end if;
end $$;
alter table recon_run drop column cleared_at;
drop index source_row_fingerprint;
create index source_row_fingerprint on source_row (org_id, fingerprint) where fingerprint <> '';
alter table import_batch drop column titles;
drop table channel_code;
alter table data_source drop column channel;
alter table provider drop constraint provider_kind_check, add constraint provider_kind_check check (kind in ('provider','acquirer','both'));
