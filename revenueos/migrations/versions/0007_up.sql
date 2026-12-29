-- ------------------------------------------------------------ channels and gateways
alter table provider drop constraint provider_kind_check, add constraint provider_kind_check check (kind in ('provider','acquirer','both','gateway'));
-- a file that holds one channel only: the mobile application, the shops, the website
alter table data_source add column channel text not null default '';
-- a file that holds several channels: the merchant or terminal number says which one
create table channel_code (id uuid primary key default gen_random_uuid(), org_id uuid not null references organization, provider_id uuid not null, code text not null check (btrim(code) <> ''), channel text not null check (btrim(channel) <> ''), active boolean not null default true, created_at timestamptz not null default now(),
  unique (org_id, id), unique (org_id, provider_id, code), foreign key (org_id, provider_id) references provider (org_id, id));
alter table channel_code enable row level security;
create policy own_org on channel_code using (org_id = current_org()) with check (org_id = current_org());
create trigger audit after insert or update or delete on channel_code for each row execute function audit_row();
grant select, insert, update (channel, active) on channel_code to revenueos_app;

-- ------------------------------------------------------------ smaller storage
-- The titles of the columns are kept once for the file, not again in every row. A row that was stored before keeps its form.
alter table import_batch add column titles text[];
-- 128 bits of the fingerprint are enough to find the same row again, and a hash index of them takes a tenth of the space
drop index source_row_fingerprint;
create index source_row_fingerprint on source_row using hash (left(fingerprint, 32)) where fingerprint <> '';

-- ------------------------------------------------------------ old runs keep their totals only
alter table recon_run add column cleared_at timestamptz;
