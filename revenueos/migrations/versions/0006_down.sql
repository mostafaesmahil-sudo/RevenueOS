-- The older program knows only accounts that are stopped everywhere. Better stopped too much than open again.
update app_user u set active = false where exists (select 1 from membership m where m.user_id = u.id and not m.active);
drop function person_change(uuid, text, boolean);
drop function password_still(uuid, text);
drop function password_set(uuid, text, text);
drop function is_admin();
drop function user_create(text, text, text, boolean);
drop function session_lookup(text, int);
create or replace function audit_row() returns trigger language plpgsql security definer set search_path = public, pg_temp as $$
declare a jsonb; b jsonb; x jsonb;
begin
  if tg_op <> 'INSERT' then b := to_jsonb(old) - 'password_hash'; end if;
  if tg_op <> 'DELETE' then a := to_jsonb(new) - 'password_hash'; end if;
  if tg_op = 'UPDATE' and a = b then
    if to_jsonb(new) = to_jsonb(old) then return null; end if;
    a := a || '{"password": "changed"}';
  end if;
  x := coalesce(a, b);
  insert into audit_log (org_id, user_id, action, record, record_id, before, after)
  values (coalesce(case when tg_table_name = 'organization' then (x->>'id')::uuid else (x->>'org_id')::uuid end, current_org()), current_person(), lower(tg_op), tg_table_name,
          coalesce(x->>'id', concat_ws('/', x->>'calendar_id', x->>'day', x->>'user_id')), b, a);
  return null;
end $$;
create or replace function auth_result(who uuid, ok boolean, tries int, minutes int) returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if ok then update app_user set failed_count = 0, locked_until = null where id = who and (failed_count > 0 or locked_until is not null);
  else
    update app_user set failed_count = case when failed_count + 1 >= tries then 0 else failed_count + 1 end, locked_until = case when failed_count + 1 >= tries then now() + make_interval(mins => minutes) else locked_until end where id = who and coalesce(locked_until <= now(), true);
  end if;
end $$;
create function session_lookup(hash text) returns table (user_id uuid, org_id uuid, role text, name text, email text) language sql stable security definer set search_path = public, pg_temp as $$
  select s.user_id, s.org_id, m.role, u.name, u.email from user_session s join membership m using (org_id, user_id) join app_user u on u.id = s.user_id where s.token_hash = hash and s.ended_at is null and s.expires_at > now() and u.active $$;
create function user_create(mail text, full_name text, hash text) returns uuid language sql security definer set search_path = public, pg_temp as $$
  insert into app_user (email, name, password_hash) values (mail, full_name, hash) returning id $$;
revoke all on function session_lookup(text), user_create(text, text, text) from public;
grant execute on function session_lookup(text), user_create(text, text, text) to revenueos_app;
grant update (role), delete on membership to revenueos_app;
revoke select (token_hash) on user_session from revenueos_app;
grant select on user_session to revenueos_app;
alter table user_session drop column seen_at;
alter table app_user drop column must_change;
alter table membership drop column active;
