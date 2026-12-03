begin;

create function public.moadoom_check_signup_profile() returns trigger
language plpgsql set search_path = pg_catalog, pg_temp as $$
declare
  metadata jsonb := coalesce(new.raw_user_meta_data, '{}'::jsonb);
  profile jsonb := metadata->'moadoom_profile';
  field text;
  birthdate date;
begin
  -- Check new public password registrations. Account updates, invitations and
  -- already-confirmed accounts provisioned administratively keep their current flow.
  if new.email is null or nullif(new.encrypted_password, '') is null
     or new.invited_at is not null or new.email_confirmed_at is not null then return new; end if;
  foreach field in array array['name','birthdate','gender','company'] loop
    if jsonb_typeof(profile->field) is distinct from 'string'
        or (profile->>field) !~ '[^[:space:]]' or length(profile->>field) > 80 then
      raise exception '모아둠 사이트에서 필수 기본정보를 입력해 주세요.' using errcode = '23514';
    end if;
  end loop;
  if (profile->>'gender') not in ('female','male','other')
      or (profile->>'birthdate') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' then
    raise exception '생년월일과 성별을 확인해 주세요.' using errcode = '23514';
  end if;
  birthdate := (profile->>'birthdate')::date;
  if birthdate > (now() at time zone interval '+09:00')::date then
    raise exception '생년월일을 확인해 주세요.' using errcode = '23514';
  end if;
  if metadata->>'moadoom_basic_notice_version' is distinct from '2026-12-03-profile'
     or nullif(metadata->>'moadoom_terms_version','') is null then
    raise exception '모아둠 사이트에서 가입 동의를 확인해 주세요.' using errcode = '23514';
  end if;
  foreach field in array array['branch','job_title','work_region'] loop
    if profile ? field and (jsonb_typeof(profile->field) is distinct from 'string'
        or length(profile->>field) > 80 or metadata->>'moadoom_profile_notice_version' is distinct from '2026-12-03-profile') then
      raise exception '추가정보와 선택 동의를 확인해 주세요.' using errcode = '23514';
    end if;
  end loop;
  return new;
end $$;
revoke all on function public.moadoom_check_signup_profile() from public, anon, authenticated;
create trigger moadoom_check_signup_profile before insert on auth.users
for each row execute function public.moadoom_check_signup_profile();
commit;
