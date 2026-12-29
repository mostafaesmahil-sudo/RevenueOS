alter table membership add active boolean not null default true;
alter table app_user add must_change boolean not null default false;
alter table user_session add seen_at timestamptz not null default now();
grant select (must_change) on app_user to revenueos_app;

-- a person who was stopped stays stopped, now in each organisation, where an administrator can open the account again
update membership m set active = false from app_user u where u.id = m.user_id and not u.active;
update app_user set active = true where not active;

-- a new password is always named in the history, also when something else changes with it
create or replace function audit_row() returns trigger language plpgsql security definer set search_path = public, pg_temp as $$
declare a jsonb; b jsonb; x jsonb;
begin
  if tg_op <> 'INSERT' then b := to_jsonb(old) - 'password_hash'; end if;
  if tg_op <> 'DELETE' then a := to_jsonb(new) - 'password_hash'; end if;
  if tg_op = 'UPDATE' then
    if to_jsonb(new) = to_jsonb(old) then return null; end if;
    if to_jsonb(new)->'password_hash' is distinct from to_jsonb(old)->'password_hash' then a := a || '{"password": "changed"}'; end if;
  end if;
  x := coalesce(a, b);
  insert into audit_log (org_id, user_id, action, record, record_id, before, after)
  values (coalesce(case when tg_table_name = 'organization' then (x->>'id')::uuid else (x->>'org_id')::uuid end, current_org()), current_person(), lower(tg_op), tg_table_name,
          coalesce(x->>'id', concat_ws('/', x->>'calendar_id', x->>'day', x->>'user_id')), b, a);
  return null;
end $$;

-- a wrong password, and the lock that follows, are seen by the auditors of the person's organisations
create or replace function auth_result(who uuid, ok boolean, tries int, minutes int) returns void language plpgsql security definer set search_path = public, pg_temp as $$
declare now_locked boolean;
begin
  if ok then update app_user set failed_count = 0, locked_until = null where id = who and (failed_count > 0 or locked_until is not null); return; end if;
  update app_user set failed_count = case when failed_count + 1 >= tries then 0 else failed_count + 1 end, locked_until = case when failed_count + 1 >= tries then now() + make_interval(mins => minutes) else locked_until end
    where id = who and coalesce(locked_until <= now(), true) returning coalesce(locked_until > now(), false) into now_locked;
  if found then
    insert into audit_log (org_id, user_id, action, record, record_id, after) select m.org_id, who, case when now_locked then 'account_locked' else 'sign_in_failed' end, 'event', '', '{}' from membership m where m.user_id = who;
  end if;
end $$;

-- a session ends at its time, when the person signs out, or when nobody used it for a while
drop function session_lookup(text);
create function session_lookup(hash text, idle_minutes int) returns table (user_id uuid, org_id uuid, role text, name text, email text, must_change boolean) language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update user_session s set seen_at = now() where s.token_hash = hash and s.ended_at is null and s.seen_at < now() - interval '1 minute' and s.seen_at > now() - make_interval(mins => idle_minutes);
  return query select s.user_id, s.org_id, m.role, u.name, u.email, u.must_change from user_session s join membership m on m.org_id = s.org_id and m.user_id = s.user_id join app_user u on u.id = s.user_id
    where s.token_hash = hash and s.ended_at is null and s.expires_at > now() and s.seen_at > now() - make_interval(mins => idle_minutes) and u.active and m.active;
end $$;

drop function user_create(text, text, text);
create function user_create(mail text, full_name text, hash text, first boolean) returns uuid language sql security definer set search_path = public, pg_temp as $$
  insert into app_user (email, name, password_hash, must_change) values (mail, full_name, hash, first) returning id $$;

create function is_admin() returns boolean language sql stable security definer set search_path = public, pg_temp as $$
  select exists (select 1 from membership m join app_user u on u.id = m.user_id where m.org_id = current_org() and m.user_id = current_person() and m.role = 'admin' and m.active and u.active) $$;

-- People change their own password. An administrator can only give a new first password, and only to a person who belongs to no other organisation.
create function password_set(who uuid, hash text, keep text) returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if who is distinct from current_person() then
    if not is_admin() then raise exception 'Only an administrator can do this' using errcode = 'restrict_violation'; end if;
    if not exists (select 1 from membership where user_id = who and org_id = current_org()) or exists (select 1 from membership where user_id = who and org_id <> current_org()) then
      raise exception 'This person was not found, or also belongs to another organisation' using errcode = 'restrict_violation'; end if;
  end if;
  update app_user set password_hash = hash, must_change = who is distinct from current_person(), failed_count = 0, locked_until = null where id = who;
  update user_session set ended_at = now() where user_id = who and ended_at is null and token_hash is distinct from keep;
end $$;

-- The password was right a moment ago. Is it still? A change that is being made waits until the new session is saved, and then ends it.
create function password_still(who uuid, hash text) returns boolean language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform 1 from app_user where id = who and password_hash = hash and active for share;
  return found;
end $$;

-- An administrator cannot change their own role or stop their own account, so one administrator always stays.
create function person_change(who uuid, new_role text, new_active boolean) returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform 1 from organization where id = current_org() for no key update;  -- one at a time, so two administrators cannot stop each other
  if not is_admin() or who is not distinct from current_person() then raise exception 'Only another administrator can change this person' using errcode = 'restrict_violation'; end if;
  update membership set role = coalesce(new_role, role), active = coalesce(new_active, active) where user_id = who and org_id = current_org();
  if not found then raise exception 'This person was not found' using errcode = 'restrict_violation'; end if;
  update user_session set ended_at = now() where user_id = who and org_id = current_org() and ended_at is null;
end $$;
revoke update (role), delete on membership from revenueos_app;
revoke select on user_session from revenueos_app;
grant select (token_hash) on user_session to revenueos_app;  -- to end a session, never to list who is working
revoke all on function session_lookup(text, int), user_create(text, text, text, boolean), is_admin(), password_set(uuid, text, text), person_change(uuid, text, boolean), password_still(uuid, text) from public;
grant execute on function session_lookup(text, int), user_create(text, text, text, boolean), password_set(uuid, text, text), person_change(uuid, text, boolean), password_still(uuid, text) to revenueos_app;
