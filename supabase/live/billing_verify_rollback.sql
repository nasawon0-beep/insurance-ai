-- Hosted integration verification. Synthetic records exist only inside this
-- transaction and are rolled back. No PG/SMTP call, card, or real account edit.
begin;
insert into auth.users(id,email,email_confirmed_at) values
 ('d52955a1-0cfa-4c5d-9200-f28875747d01','billing-qa-a-20261129@example.test',now()),
 ('d52955a1-0cfa-4c5d-9200-f28875747d02','billing-qa-b-20261129@example.test',now());
insert into public.moadoom_billing_accounts(user_id,status,period_start,period_end)
 values('d52955a1-0cfa-4c5d-9200-f28875747d01','active',now(),now()+interval '1 month');
insert into public.moadoom_billing_payments(id,user_id,order_id,amount,status,paid_at) values
 ('d52955a1-0cfa-4c5d-9200-f28875747d03','d52955a1-0cfa-4c5d-9200-f28875747d01','rollback_billing_a_20261129',5990,'paid',now()),
 ('d52955a1-0cfa-4c5d-9200-f28875747d04','d52955a1-0cfa-4c5d-9200-f28875747d02','rollback_billing_b_20261129',5990,'paid',now());
set local role authenticated;
set local request.jwt.claims='{"sub":"d52955a1-0cfa-4c5d-9200-f28875747d01","role":"authenticated"}';
do $$
declare b jsonb; r1 jsonb; r2 jsonb;
begin
 b:=public.moadoom_my_billing();
 if jsonb_array_length(b->'payments')<>1 or b->'payments'->0->>'order_id'<>'rollback_billing_a_20261129'
   or b->>'payments_enabled'<>'false' then raise exception 'ownership or disabled-payment check failed'; end if;
 b:=public.moadoom_cancel_billing();
 if b->'subscription'->>'cancel_at_period_end'<>'true' then raise exception 'cancel not reflected'; end if;
 b:=public.moadoom_cancel_billing();
 r1:=public.moadoom_request_billing_refund('d52955a1-0cfa-4c5d-9200-f28875747d03','unused');
 r2:=public.moadoom_request_billing_refund('d52955a1-0cfa-4c5d-9200-f28875747d03','unused');
 if r1->>'request_id'<>r2->>'request_id' or r2->'billing'->'payments'->0->>'status'<>'paid'
   then raise exception 'refund deduplication or receipt-only check failed'; end if;
 begin
   perform public.moadoom_request_billing_refund('d52955a1-0cfa-4c5d-9200-f28875747d04','unused');
   raise exception 'cross-account request allowed';
 exception when insufficient_privilege then null; end;
 begin perform public.moadoom_admin_billing_refunds(); raise exception 'member accessed admin queue';
 exception when insufficient_privilege then null; end;
 begin perform 1 from public.moadoom_billing_payments; raise exception 'direct table access allowed';
 exception when insufficient_privilege then null; end;
end $$;
reset role;
do $$ begin
 if (select count(*) from public.moadoom_billing_events where user_id='d52955a1-0cfa-4c5d-9200-f28875747d01')<>2
   then raise exception 'duplicate events'; end if;
end $$;
insert into public.moadoom_member_roles(user_id,role,granted_by)
 values('d52955a1-0cfa-4c5d-9200-f28875747d02','admin','transactional synthetic QA');
set local role authenticated;
set local request.jwt.claims='{"sub":"d52955a1-0cfa-4c5d-9200-f28875747d02","role":"authenticated"}';
do $$ begin
 if jsonb_array_length(public.moadoom_admin_billing_refunds())<>1 then raise exception 'admin queue failed'; end if;
end $$;
reset role;
delete from auth.users where id='d52955a1-0cfa-4c5d-9200-f28875747d01';
do $$ begin
 if exists(select 1 from public.moadoom_billing_accounts where user_id='d52955a1-0cfa-4c5d-9200-f28875747d01')
   or exists(select 1 from public.moadoom_billing_payments where id='d52955a1-0cfa-4c5d-9200-f28875747d03' and user_id is not null)
   then raise exception 'account unlink failed'; end if;
end $$;
rollback;
select jsonb_build_object(
 'transactional_checks','passed and rolled back',
 'billing_table_count',(select count(*) from pg_tables where schemaname='public' and tablename like 'moadoom_billing_%'),
 'rls_enabled_count',(select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relname in ('moadoom_billing_accounts','moadoom_billing_payments','moadoom_billing_refund_requests','moadoom_billing_events') and c.relrowsecurity),
 'persisted_payments',(select count(*) from public.moadoom_billing_payments),
 'persisted_accounts',(select count(*) from public.moadoom_billing_accounts),
 'synthetic_accounts_remaining',(select count(*) from auth.users where id in ('d52955a1-0cfa-4c5d-9200-f28875747d01','d52955a1-0cfa-4c5d-9200-f28875747d02')),
 'legacy_subscription_fingerprint',(select md5(coalesce(string_agg(to_jsonb(s)::text,',' order by user_id),'')) from public.moadoom_subscriptions s),
 'legacy_functions_fingerprint',(select md5(string_agg(pg_get_functiondef(p.oid),'' order by p.proname)) from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and p.proname in ('moadoom_my_entitlement','moadoom_cleanup_deleted_account','moadoom_require_role'))
) as verification;
