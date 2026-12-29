-- A sales or accounting system that is read directly. Nothing here is a secret: the keys are kept outside the database, on the computer that runs the program.
create table connection (id uuid primary key default gen_random_uuid(), org_id uuid not null references organization, source_id uuid not null, system text not null check (system in ('odoo','netsuite','web')), settings jsonb not null, active boolean not null default true,
  every_day int check (every_day between 1 and 31), at_hour int not null default 6 check (at_hour between 0 and 23), day_by uuid, day_tried date, created_by uuid not null, created_at timestamptz not null default clock_timestamp(),
  unique (org_id, id), foreign key (org_id, source_id) references data_source (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id), foreign key (org_id, day_by) references membership (org_id, user_id), check (every_day is null or day_by is not null));
create unique index connection_one on connection (source_id) where active;
-- Every time a system was asked for its records: what came, or why nothing came.
create table connection_pull (id uuid primary key default gen_random_uuid(), org_id uuid not null, connection_id uuid not null, date_from date not null, date_to date not null, answer text not null check (answer in ('saved','nothing new','refused')), rows_read int not null default 0, batch_id uuid, said text not null default '', theirs text not null default '',
  alone boolean not null default false, started_at timestamptz not null, created_by uuid not null, created_at timestamptz not null default clock_timestamp(),
  unique (org_id, id), foreign key (org_id, connection_id) references connection (org_id, id), foreign key (org_id, batch_id) references import_batch (org_id, id), foreign key (org_id, created_by) references membership (org_id, user_id), check (date_from <= date_to), check ((answer = 'saved') = (batch_id is not null)));
create index connection_pull_of on connection_pull (connection_id, created_at desc);

-- Only a sales system or an accounting system is read this way. The bank and the card provider keep their files.
create function connection_fits() returns trigger language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if not exists (select 1 from data_source s where s.id = new.source_id and s.org_id = new.org_id and s.active and (s.kind = 'ledger' or s.kind = 'pos' and new.system <> 'netsuite')) then
    raise exception 'This source cannot be read from this system' using errcode = 'restrict_violation';
  end if;
  return new;
end $$;
create trigger fits before insert on connection for each row execute function connection_fits();
create trigger history before delete or truncate on connection for each statement execute function never_change();
create trigger history before update or delete or truncate on connection_pull for each statement execute function never_change();
do $$ declare t text; begin
  foreach t in array array['connection','connection_pull'] loop
    execute format('create trigger own_name before insert on %I for each row execute function own_name()', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
    execute format('alter table %I enable row level security', t);
    execute format('create policy own_org on %I using (org_id = current_org()) with check (org_id = current_org())', t);
    execute format('grant select, insert on %I to revenueos_app', t);
  end loop;
end $$;
create policy own_company on connection as restrictive using ((select sees_all()) or source_id in (select id from data_source));
create policy own_company on connection_pull as restrictive using ((select sees_all()) or connection_id in (select id from connection));
grant update (settings, active, every_day, at_hour, day_by, day_tried) on connection to revenueos_app;

-- The daily reading works in the name of the person who asked for it. When that person is stopped or has another role, it stops as well.
create function connections_due(today date, hour int) returns table (id uuid, org_id uuid, user_id uuid, role text, name text, email text) language sql stable security definer set search_path = public, pg_temp as $$
  select k.id, k.org_id, m.user_id, m.role, u.name, u.email from connection k join membership m on m.org_id = k.org_id and m.user_id = k.day_by and m.active join app_user u on u.id = m.user_id and u.active
  where k.active and k.every_day is not null and hour >= k.at_hour and k.day_tried is distinct from today order by k.created_at $$;
revoke all on function connection_fits(), connections_due(date, int) from public;
grant execute on function connections_due(date, int) to revenueos_app;
