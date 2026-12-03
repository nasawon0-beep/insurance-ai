-- No launch gates change here. Expose safe status and a real worker heartbeat.
begin;
create table public.moadoom_pay_worker_health (
 mode text primary key references public.moadoom_pay_config(mode),
 completed_at timestamptz not null,
 processed integer not null check(processed between 0 and 2),
 pending boolean not null
);
alter table public.moadoom_pay_worker_health enable row level security;
revoke all on public.moadoom_pay_worker_health from public,anon,authenticated;
grant select,insert,update on public.moadoom_pay_worker_health to service_role;

create function public.moadoom_pay_heartbeat(m text,processed integer,pending boolean) returns void
language sql security definer set search_path='' as $$
 insert into public.moadoom_pay_worker_health(mode,completed_at,processed,pending) values(m,now(),processed,pending)
 on conflict(mode) do update set completed_at=excluded.completed_at,processed=excluded.processed,pending=excluded.pending
$$;
revoke all on function public.moadoom_pay_heartbeat(text,integer,boolean) from public,anon,authenticated;
grant execute on function public.moadoom_pay_heartbeat(text,integer,boolean) to service_role;

create or replace function public.moadoom_pay_status(uid uuid,m text) returns jsonb
language sql stable security definer set search_path='' as $$
 select jsonb_build_object('mode',m,'amount',5990,'payments_enabled',coalesce((select enabled from public.moadoom_pay_config where mode=m),false),
 'can_begin',exists(select 1 from public.moadoom_pay_config where mode=m and enabled)
   and not exists(select 1 from public.moadoom_pay_contracts c where c.user_id=uid and c.mode=m
     and (c.state='active' or c.billing_cipher is not null or exists(select 1 from public.moadoom_pay_jobs j where j.contract_id=c.id and j.state in ('ready','running','uncertain')))),
 'subscription',(select jsonb_build_object('status',c.state,'period_start',c.period_start,'period_end',c.period_end,'cancel_at_period_end',c.canceled_at is not null) from public.moadoom_pay_contracts c where user_id=uid and mode=m),
 'payments',coalesce((select jsonb_agg(row order by paid_at desc) from (select p.paid_at,jsonb_build_object('id',p.id,'order_id',p.order_id,'amount',p.amount,'refunded_amount',p.refunded,'paid_at',p.paid_at,'receipt_url',p.receipt_url) row from public.moadoom_pay_ledger p join public.moadoom_pay_contracts c on c.id=p.contract_id where c.user_id=uid and c.mode=m order by p.paid_at desc limit 20)x),'[]'),
 'pending',exists(select 1 from public.moadoom_pay_jobs j join public.moadoom_pay_contracts c on c.id=j.contract_id where c.user_id=uid and c.mode=m and j.state in ('ready','running','uncertain')))
$$;

-- A rejected renewal was previously visible only in the private runtime table.
-- The member sees failure/pending even if the previous paid period has expired.
create or replace function public.moadoom_my_billing() returns jsonb
language sql stable security definer set search_path='' as $$
 select public.moadoom_my_billing_management_v1()||jsonb_build_object(
   'payments_enabled',coalesce((select enabled from public.moadoom_pay_config where mode='live'),false),
   'runtime_status',(select state from public.moadoom_pay_contracts where user_id=auth.uid() and mode='live'),
   'processing',exists(select 1 from public.moadoom_pay_jobs j join public.moadoom_pay_contracts c on c.id=j.contract_id where c.user_id=auth.uid() and c.mode='live' and j.state in ('ready','running','uncertain')))
$$;

-- Aggregate-only operator view: no keys, provider bodies or customer information.
create function public.moadoom_admin_pay_health() returns jsonb
language plpgsql stable security definer set search_path='' as $$
begin
 perform public.moadoom_require_role(array['owner','admin']);
 return jsonb_build_object(
 'server_now',now(),
 'modes',(select jsonb_agg(jsonb_build_object('mode',c.mode,'enabled',c.enabled,'renewals_enabled',c.renewals_enabled,'last_worker_at',h.completed_at,'worker_stale',h.completed_at is null or h.completed_at<now()-interval '15 minutes')) from public.moadoom_pay_config c left join public.moadoom_pay_worker_health h using(mode)),
 'waiting',(select count(*) from public.moadoom_pay_jobs where state in ('ready','running','uncertain')),
 'attention',(select count(*) from public.moadoom_pay_jobs where state='uncertain' and (first_attempt_at<now()-interval '15 minutes' or next_at='infinity')),
 'failed',(select count(*) from public.moadoom_pay_jobs where state='failed'),
 'refund_requests',(select count(*) from public.moadoom_billing_refund_requests where status in ('requested','processing')));
end $$;
revoke all on function public.moadoom_admin_pay_health() from public,anon;
grant execute on function public.moadoom_admin_pay_health() to authenticated;
commit;
