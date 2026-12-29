-- Where a file comes from decides its company and its usual currency.
alter table data_source add column entity_id uuid, add column currency text references currency(code), add foreign key (org_id, entity_id) references legal_entity (org_id, id);

alter table import_batch add column rows_ignored int, add column rows_blank int, add column mapping jsonb, add column parser text, add column totals jsonb, add column notes jsonb;
alter table source_row drop constraint source_row_quality_check, add constraint source_row_quality_check check (quality in ('accepted','warned','rejected','ignored'));
-- the fingerprint finds the same row again in an overlapping file
alter table source_row add column fingerprint text not null default '';
create index source_row_fingerprint on source_row (org_id, fingerprint) where fingerprint <> '';

-- Column choices made by a person. A change is a new version.
create table import_mapping (id uuid primary key default gen_random_uuid(), org_id uuid not null, source_id uuid not null, signature text not null, version int not null check (version > 0), mapping jsonb not null, created_by uuid not null, created_at timestamptz not null default now(),
  unique (org_id, source_id, signature, version), foreign key (org_id, source_id) references data_source (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id));
alter table import_mapping enable row level security;
create policy own_org on import_mapping using (org_id = current_org()) with check (org_id = current_org());
create trigger history before update or delete or truncate on import_mapping for each statement execute function never_change();
create trigger audit after insert on import_mapping for each row execute function audit_row();
grant select, insert on import_mapping to revenueos_app;
grant update (rows_ignored, rows_blank, totals, notes) on import_batch to revenueos_app;

-- An import closes only when the database agrees with every count and every amount.
-- The rows are new, so the server has no statistics about them yet: without this setting it compares them one by one and never finishes.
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
