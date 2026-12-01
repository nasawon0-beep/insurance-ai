begin;
create or replace function public.moadoom_pay_claim(jid uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype; j public.moadoom_pay_jobs%rowtype; cid uuid;
begin
 select contract_id into cid from public.moadoom_pay_jobs where id=jid;
 select * into c from public.moadoom_pay_contracts where id=cid for update;
 select * into j from public.moadoom_pay_jobs where id=jid for update;
 if not found or j.state in ('done','failed','canceled') or j.next_at>now() or j.lease_until>now() then return null; end if;
 if j.kind in ('issue','charge') and j.first_attempt_at is null and (c.canceled_at is not null or c.user_id is null or not exists(select 1 from public.moadoom_pay_config where mode=c.mode and enabled) or (j.kind='charge' and coalesce((j.payload->>'cycle')::integer,0)>0 and not exists(select 1 from public.moadoom_pay_config where mode=c.mode and renewals_enabled))) then
   update public.moadoom_pay_jobs set state='canceled',secret_cipher=null where id=j.id; return null;
 end if;
 if j.first_attempt_at<now()-interval '14 days' then
   update public.moadoom_pay_jobs set state='uncertain',error_code='manual_reconciliation_required',next_at='infinity',lease_until=null where id=j.id; return null;
 end if;
 update public.moadoom_pay_jobs set state='running',attempts=attempts+1,first_attempt_at=coalesce(first_attempt_at,now()),lease_until=now()+interval '3 minutes',updated_at=now() where id=j.id returning * into j;
 return jsonb_build_object('job',to_jsonb(j),'contract',to_jsonb(c),'email',(select email from auth.users where id=c.user_id));
end $$;
commit;
