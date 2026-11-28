-- Additive billing management. No PG keys, charging jobs, paid entitlement grants,
-- or changes to existing free/admin entitlements. New payments remain disabled.
begin;

create table public.moadoom_billing_accounts (
  user_id uuid primary key references auth.users(id) on delete cascade,
  status text not null check (status in ('active','past_due','ended')),
  plan text not null default 'MONTHLY_5990' check (plan='MONTHLY_5990'),
  period_start timestamptz not null,
  period_end timestamptz not null check (period_end > period_start),
  cancel_at_period_end boolean not null default false,
  cancel_requested_at timestamptz,
  updated_at timestamptz not null default now(),
  check (not cancel_at_period_end or cancel_requested_at is not null)
);

create table public.moadoom_billing_payments (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references auth.users(id) on delete set null,
  provider text not null default 'toss' check (provider='toss'),
  order_id text not null unique check (length(order_id) between 6 and 64),
  amount integer not null check (amount=5990),
  refunded_amount integer not null default 0 check (refunded_amount between 0 and amount),
  currency text not null default 'KRW' check (currency='KRW'),
  status text not null check (status in ('paid','partially_refunded','refunded','failed')),
  paid_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check ((status='paid' and refunded_amount=0 and paid_at is not null)
    or (status='partially_refunded' and refunded_amount>0 and refunded_amount<amount and paid_at is not null)
    or (status='refunded' and refunded_amount=amount and paid_at is not null)
    or (status='failed' and refunded_amount=0 and paid_at is null))
);
create index moadoom_billing_payments_user on public.moadoom_billing_payments(user_id,created_at desc);

create table public.moadoom_billing_refund_requests (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references auth.users(id) on delete set null,
  payment_id uuid not null references public.moadoom_billing_payments(id),
  reason text not null check (reason in ('unused','not_needed','duplicate','service_issue','other')),
  status text not null default 'requested' check (status in ('requested','processing','resolved','rejected')),
  created_at timestamptz not null default now(),
  processed_at timestamptz,
  check ((status in ('requested','processing') and processed_at is null)
    or (status in ('resolved','rejected') and processed_at is not null))
);
create unique index moadoom_billing_refund_open on public.moadoom_billing_refund_requests(payment_id)
  where status in ('requested','processing');
create index moadoom_billing_refunds_user on public.moadoom_billing_refund_requests(user_id,created_at desc);

create table public.moadoom_billing_events (
  id bigint generated always as identity primary key,
  user_id uuid references auth.users(id) on delete set null,
  event text not null check (event in ('cancel_requested','refund_requested')),
  reference_id uuid,
  created_at timestamptz not null default now()
);

-- No direct member access, even for a user's own records. The RPC surface below
-- deliberately excludes provider credentials and only exposes the caller's rows.
alter table public.moadoom_billing_accounts enable row level security;
alter table public.moadoom_billing_payments enable row level security;
alter table public.moadoom_billing_refund_requests enable row level security;
alter table public.moadoom_billing_events enable row level security;
revoke all on public.moadoom_billing_accounts,public.moadoom_billing_payments,
  public.moadoom_billing_refund_requests,public.moadoom_billing_events from public,anon,authenticated;
revoke all on sequence public.moadoom_billing_events_id_seq from public,anon,authenticated;
grant select,insert,update,delete on public.moadoom_billing_accounts,public.moadoom_billing_payments,
  public.moadoom_billing_refund_requests,public.moadoom_billing_events to service_role;
grant usage,select on sequence public.moadoom_billing_events_id_seq to service_role;

create function public.moadoom_billing_member() returns uuid
language plpgsql stable security definer set search_path='' as $$
declare me uuid := auth.uid();
begin
  if me is null or not exists(select 1 from auth.users where id=me and email_confirmed_at is not null) then
    raise exception 'confirmed account required' using errcode='28000';
  end if;
  return me;
end $$;
revoke all on function public.moadoom_billing_member() from public,anon,authenticated;

create function public.moadoom_my_billing() returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare me uuid := public.moadoom_billing_member(); result jsonb;
begin
  select jsonb_build_object(
    'schema_version',1,'payments_enabled',false,'amount',5990,'currency','KRW',
    'subscription',coalesce((select jsonb_build_object(
      'status',case when a.period_end<=now() then 'ended' else a.status end,
      'plan',a.plan,'period_start',a.period_start,'period_end',a.period_end,
      'cancel_at_period_end',a.cancel_at_period_end,'cancel_requested_at',a.cancel_requested_at,
      'can_cancel',a.status in ('active','past_due') and a.period_end>now() and not a.cancel_at_period_end)
      from public.moadoom_billing_accounts a where a.user_id=me),jsonb_build_object('status','none','can_cancel',false)),
    'payments',coalesce((select jsonb_agg(x.row order by x.created_at desc,x.id desc) from (
      select p.id,p.created_at,jsonb_build_object('id',p.id,'order_id',p.order_id,'amount',p.amount,
        'refunded_amount',p.refunded_amount,'status',p.status,'paid_at',p.paid_at,'created_at',p.created_at,
        'can_request_refund',p.status in ('paid','partially_refunded') and not exists(
          select 1 from public.moadoom_billing_refund_requests r where r.payment_id=p.id and r.status in ('requested','processing')))
        as row from public.moadoom_billing_payments p where p.user_id=me order by p.created_at desc,p.id desc limit 20
      ) x),'[]'::jsonb),
    'refund_requests',coalesce((select jsonb_agg(x.row order by x.created_at desc,x.id desc) from (
      select r.id,r.created_at,jsonb_build_object('id',r.id,'payment_id',r.payment_id,'reason',r.reason,
        'status',r.status,'created_at',r.created_at,'processed_at',r.processed_at) as row
      from public.moadoom_billing_refund_requests r where r.user_id=me order by r.created_at desc,r.id desc limit 20
      ) x),'[]'::jsonb),'server_now',now()) into result;
  return result;
end $$;
revoke all on function public.moadoom_my_billing() from public,anon;
grant execute on function public.moadoom_my_billing() to authenticated;

create function public.moadoom_cancel_billing() returns jsonb
language plpgsql volatile security definer set search_path='' as $$
declare me uuid := public.moadoom_billing_member(); a public.moadoom_billing_accounts%rowtype;
begin
  select * into a from public.moadoom_billing_accounts where user_id=me for update;
  if found and a.status in ('active','past_due') and a.period_end>now() and not a.cancel_at_period_end then
    update public.moadoom_billing_accounts set cancel_at_period_end=true,cancel_requested_at=now(),updated_at=now() where user_id=me;
    insert into public.moadoom_billing_events(user_id,event) values(me,'cancel_requested');
  end if;
  -- Cancellation preserves the paid period and every legacy entitlement. A later
  -- renewal worker MUST lock/read this flag before accepting a new charge.
  return public.moadoom_my_billing();
end $$;
revoke all on function public.moadoom_cancel_billing() from public,anon;
grant execute on function public.moadoom_cancel_billing() to authenticated;

create function public.moadoom_request_billing_refund(payment uuid,reason_code text) returns jsonb
language plpgsql volatile security definer set search_path='' as $$
declare me uuid := public.moadoom_billing_member(); p public.moadoom_billing_payments%rowtype; request_id uuid;
begin
  if reason_code is null or reason_code not in ('unused','not_needed','duplicate','service_issue','other') then
    raise exception 'invalid refund reason' using errcode='22023';
  end if;
  select * into p from public.moadoom_billing_payments where id=payment and user_id=me for update;
  if not found then raise exception 'payment unavailable' using errcode='42501'; end if;
  if p.status not in ('paid','partially_refunded') or p.refunded_amount>=p.amount then
    raise exception 'payment not refundable' using errcode='22023';
  end if;
  select id into request_id from public.moadoom_billing_refund_requests where payment_id=payment and status in ('requested','processing');
  if request_id is null then
    insert into public.moadoom_billing_refund_requests(user_id,payment_id,reason) values(me,payment,reason_code) returning id into request_id;
    insert into public.moadoom_billing_events(user_id,event,reference_id) values(me,'refund_requested',request_id);
  end if;
  -- Request receipt only: no false claim of a PG refund or automatic eligibility decision.
  return jsonb_build_object('request_id',request_id,'billing',public.moadoom_my_billing());
end $$;
revoke all on function public.moadoom_request_billing_refund(uuid,text) from public,anon;
grant execute on function public.moadoom_request_billing_refund(uuid,text) to authenticated;

create function public.moadoom_admin_billing_refunds() returns jsonb
language plpgsql stable security definer set search_path='' as $$
begin
  perform public.moadoom_require_role(array['owner','admin']);
  return coalesce((select jsonb_agg(x.row order by x.created_at,x.id) from (
    select r.id,r.created_at,jsonb_build_object('id',r.id,'user_id',r.user_id,'email',u.email,
      'order_id',p.order_id,'amount',p.amount,'refunded_amount',p.refunded_amount,'payment_status',p.status,
      'reason',r.reason,'status',r.status,'created_at',r.created_at) as row
    from public.moadoom_billing_refund_requests r join public.moadoom_billing_payments p on p.id=r.payment_id
    left join auth.users u on u.id=r.user_id where r.status in ('requested','processing')
    order by r.created_at,r.id limit 100) x),'[]'::jsonb);
end $$;
revoke all on function public.moadoom_admin_billing_refunds() from public,anon;
grant execute on function public.moadoom_admin_billing_refunds() to authenticated;

comment on table public.moadoom_billing_payments is 'Server-verified payment ledger only. Empty at rollout. No card, billing key, payment key, email, or name storage. Paid launch requires verified PG writer and retention policy.';
comment on function public.moadoom_my_billing() is '2026-11-29 management rollout: new payments are disabled; authenticated callers see only their billing records.';
commit;
