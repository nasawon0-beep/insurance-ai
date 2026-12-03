begin;

create function public.moadoom_admin_member_directory(q text default '', page_number integer default 0)
returns table (user_id uuid, email text, member_name text, company text, created_at timestamptz,
               email_confirmed boolean, role text, subscription jsonb)
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
declare
  needle text := lower(trim(coalesce(q, '')));
begin
  perform public.moadoom_require_role(array['owner','admin']);
  return query
    select u.id, u.email::text, left(p.info->>'name',80), left(p.info->>'company',80), u.created_at,
           u.email_confirmed_at is not null, public.moadoom_role_of(u.id), public.moadoom_subscription_state(u.id)
    from auth.users u
    cross join lateral (select u.raw_user_meta_data->'moadoom_profile' as info) p
    where needle = '' or strpos(lower(u.email), needle) > 0
       or strpos(lower(p.info->>'name'), needle) > 0 or strpos(lower(p.info->>'company'), needle) > 0
    order by u.created_at desc, u.id
    limit 26 offset (25::bigint * greatest(0, page_number));
end $$;
revoke all on function public.moadoom_admin_member_directory(text,integer) from public, anon;
grant execute on function public.moadoom_admin_member_directory(text,integer) to authenticated;

create function public.moadoom_admin_member_profile_detail(target uuid) returns jsonb
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
declare
  detail jsonb;
  profile jsonb;
begin
  -- The existing detail function authorizes the caller before returning a member.
  detail := public.moadoom_admin_member_detail(target);
  select u.raw_user_meta_data->'moadoom_profile' into profile from auth.users u where u.id = target;
  return detail || jsonb_build_object('profile', jsonb_build_object(
    'name', left(profile->>'name',80), 'birthdate', left(profile->>'birthdate',10),
    'gender', left(profile->>'gender',10), 'company', left(profile->>'company',80),
    'branch', left(profile->>'branch',80), 'job_title', left(profile->>'job_title',80),
    'work_region', left(profile->>'work_region',80)));
end $$;
revoke all on function public.moadoom_admin_member_profile_detail(uuid) from public, anon;
grant execute on function public.moadoom_admin_member_profile_detail(uuid) to authenticated;
notify pgrst, 'reload schema';
commit;
