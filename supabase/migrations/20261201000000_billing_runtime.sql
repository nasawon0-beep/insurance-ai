-- Additive billing engine. Test and live are isolated; live starts disabled.
begin;
create table public.moadoom_pay_config (
  mode text primary key check(mode in ('test','live')),
  enabled boolean not null default false,
  renewals_enabled boolean not null default false
);
insert into public.moadoom_pay_config(mode) values('test'),('live');
create table public.moadoom_pay_testers (
 user_id uuid primary key references auth.users(id) on delete cascade
);
create table public.moadoom_pay_contracts (
 id uuid primary key default gen_random_uuid(),
 user_id uuid references auth.users(id) on delete set null,
 mode text not null references public.moadoom_pay_config(mode),
 customer_key text not null unique default gen_random_uuid()::text,
 state text not null default 'pending' check(state in ('pending','active','past_due','ended','canceled','deleting')),
 checkout_id uuid not null default gen_random_uuid(),
 checkout_expires timestamptz not null default now()+interval '30 minutes',
 consent_version text not null default '2026-12-01-monthly-5990-v1',
 consent_at timestamptz not null default now(),
 billing_cipher text,
 anchor_at timestamptz,
 cycle integer not null default 0 check(cycle>=0),
 period_start timestamptz,
 period_end timestamptz,
 canceled_at timestamptz,
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now(),
 unique(user_id,mode)
);
create table public.moadoom_pay_jobs (
 id uuid primary key default gen_random_uuid(),
 contract_id uuid not null references public.moadoom_pay_contracts(id) on delete cascade,
 kind text not null check(kind in ('issue','charge','refund','revoke','reconcile')),
 dedupe text not null unique,
 state text not null default 'ready' check(state in ('ready','running','done','uncertain','failed','canceled')),
 payload jsonb not null default '{}',
 secret_cipher text,
 lease_until timestamptz,
 next_at timestamptz not null default now(),
 attempts integer not null default 0,
 first_attempt_at timestamptz,
 error_code text,
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now()
);
create table public.moadoom_pay_ledger (
 id uuid primary key, -- equals charge job ID; also live member-ledger ID
 contract_id uuid not null references public.moadoom_pay_contracts(id) on delete cascade,
 order_id text not null unique,
 payment_cipher text not null,
 amount integer not null check(amount=5990),
 refunded integer not null default 0 check(refunded between 0 and 5990),
 paid_at timestamptz not null,
 period_start timestamptz not null,
 period_end timestamptz not null,
 receipt_url text,
 updated_at timestamptz not null default now()
);
create index moadoom_pay_jobs_due on public.moadoom_pay_jobs(next_at) where state in ('ready','running','uncertain');
create index moadoom_pay_contracts_due on public.moadoom_pay_contracts(period_end) where state='active';
alter table public.moadoom_pay_config enable row level security;
alter table public.moadoom_pay_testers enable row level security;
alter table public.moadoom_pay_contracts enable row level security;
alter table public.moadoom_pay_jobs enable row level security;
alter table public.moadoom_pay_ledger enable row level security;
revoke all on public.moadoom_pay_config,public.moadoom_pay_testers,public.moadoom_pay_contracts,public.moadoom_pay_jobs,public.moadoom_pay_ledger from public,anon,authenticated;
grant select,insert,update,delete on public.moadoom_pay_config,public.moadoom_pay_testers,public.moadoom_pay_contracts,public.moadoom_pay_jobs,public.moadoom_pay_ledger to service_role;

-- Calendar anniversary in Korea, not fixed 30 days or repeated clipped months.
create function public.moadoom_pay_anniversary(anchor timestamptz,n integer) returns timestamptz
language sql immutable set search_path='' as $$
 select ((anchor at time zone interval '09:00')+make_interval(months=>n)) at time zone interval '09:00'
$$;

create function public.moadoom_pay_begin(uid uuid,m text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype;
begin
 if not exists(select 1 from auth.users where id=uid and email_confirmed_at is not null) then raise exception 'confirmed account required' using errcode='28000'; end if;
 if not exists(select 1 from public.moadoom_pay_config where mode=m and enabled) or
 (m='test' and not exists(select 1 from public.moadoom_pay_testers where user_id=uid)) then raise exception 'payments unavailable' using errcode='42501'; end if;
 perform pg_advisory_xact_lock(hashtextextended('pay:'||uid::text||m,0));
 select * into c from public.moadoom_pay_contracts where user_id=uid and mode=m for update;
 if found then
   if c.state='active' or c.billing_cipher is not null or exists(select 1 from public.moadoom_pay_jobs where contract_id=c.id and state in ('running','uncertain','ready')) then
     raise exception 'existing subscription or pending operation' using errcode='22023';
   end if;
   if c.state='pending' and c.checkout_expires>now() then
     return jsonb_build_object('state',c.checkout_id,'customerKey',c.customer_key,'amount',5990,'mode',m);
   end if;
   update public.moadoom_pay_contracts set state='pending',customer_key=gen_random_uuid()::text,checkout_id=gen_random_uuid(),checkout_expires=now()+interval '30 minutes',consent_at=now(),canceled_at=null,anchor_at=null,cycle=0,period_start=null,period_end=null,updated_at=now() where id=c.id returning * into c;
 else
   insert into public.moadoom_pay_contracts(user_id,mode) values(uid,m) returning * into c;
 end if;
 return jsonb_build_object('state',c.checkout_id,'customerKey',c.customer_key,'amount',5990,'mode',m);
end $$;

create function public.moadoom_pay_auth(uid uuid,m text,checkout uuid,customer text,cipher text,auth_hash text) returns uuid
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype; j public.moadoom_pay_jobs%rowtype;
begin
 select * into c from public.moadoom_pay_contracts where user_id=uid and mode=m and checkout_id=checkout and customer_key=customer for update;
 if not found or c.checkout_expires<now() or c.canceled_at is not null then raise exception 'invalid checkout' using errcode='22023'; end if;
 select * into j from public.moadoom_pay_jobs where dedupe='issue:'||checkout::text;
 if found then
   if j.payload->>'auth_hash'<>auth_hash then raise exception 'checkout already submitted' using errcode='22023'; end if;
   return j.id;
 end if;
 if c.state<>'pending' or cipher is null or length(cipher)>8192 or length(auth_hash)<>64 then raise exception 'invalid checkout' using errcode='22023'; end if;
 insert into public.moadoom_pay_jobs(contract_id,kind,dedupe,secret_cipher,payload) values(c.id,'issue','issue:'||checkout::text,cipher,jsonb_build_object('auth_hash',auth_hash)) returning id into j.id;
 return j.id;
end $$;

create function public.moadoom_pay_cancel(uid uuid,m text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype; inflight boolean;
begin
 select * into c from public.moadoom_pay_contracts where user_id=uid and mode=m for update;
 if not found then return jsonb_build_object('canceled',true,'inflight',false); end if;
 update public.moadoom_pay_contracts set canceled_at=coalesce(canceled_at,now()),state=case when state='pending' then 'canceled' else state end,updated_at=now() where id=c.id;
 select exists(select 1 from public.moadoom_pay_jobs where contract_id=c.id and kind in ('issue','charge') and first_attempt_at is not null and state in ('running','uncertain','ready')) into inflight;
 update public.moadoom_pay_jobs set state='canceled',secret_cipher=null where contract_id=c.id and kind in ('charge','issue') and first_attempt_at is null and state='ready';
 if m='live' then update public.moadoom_billing_accounts set cancel_at_period_end=true,cancel_requested_at=coalesce(cancel_requested_at,now()),updated_at=now() where user_id=uid; end if;
 return jsonb_build_object('canceled',true,'inflight',inflight);
end $$;

-- One claim serializes with cancellation. An already-started charge is reconciled,
-- never replaced with a fresh order. No automatic retry of a definite decline.
create function public.moadoom_pay_claim(jid uuid) returns jsonb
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

create function public.moadoom_pay_retry(jid uuid,definite boolean,code text) returns void
language plpgsql security definer set search_path='' as $$
begin
 update public.moadoom_pay_jobs set state=case when definite then 'failed' else 'uncertain' end,lease_until=null,next_at=now()+interval '5 minutes',error_code=left(code,80),updated_at=now() where id=jid and state<>'done';
 update public.moadoom_pay_contracts c set state='past_due',updated_at=now() from public.moadoom_pay_jobs j where j.id=jid and j.contract_id=c.id and j.kind='charge' and definite;
end $$;

create function public.moadoom_pay_issued(jid uuid,billing text) returns uuid
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype; j public.moadoom_pay_jobs%rowtype; next_id uuid;
begin
 select * into c from public.moadoom_pay_contracts where id=(select contract_id from public.moadoom_pay_jobs where id=jid) for update;
 select * into j from public.moadoom_pay_jobs where id=jid for update;
 if j.kind<>'issue' or j.state not in ('running','uncertain','done') then raise exception 'invalid operation'; end if;
 if j.state='done' then select id into next_id from public.moadoom_pay_jobs where dedupe='first:'||jid::text; return next_id; end if;
 update public.moadoom_pay_contracts set billing_cipher=billing,updated_at=now() where id=c.id;
 update public.moadoom_pay_jobs set state='done',secret_cipher=null,lease_until=null,updated_at=now() where id=jid;
 if c.user_id is not null and c.canceled_at is null then
   insert into public.moadoom_pay_jobs(contract_id,kind,dedupe,payload) values(c.id,'charge','first:'||jid::text,jsonb_build_object('cycle',0)) returning id into next_id;
 end if;
 return next_id;
end $$;

create function public.moadoom_pay_paid(jid uuid,paid timestamptz,payment text,receipt text) returns void
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype; j public.moadoom_pay_jobs%rowtype; start_at timestamptz; end_at timestamptz; n integer; ord text;
begin
 select * into c from public.moadoom_pay_contracts where id=(select contract_id from public.moadoom_pay_jobs where id=jid) for update;
 select * into j from public.moadoom_pay_jobs where id=jid for update;
 if j.state='done' then return; end if;
 if j.kind<>'charge' or j.state not in ('running','uncertain') or payment is null or paid is null then raise exception 'invalid operation'; end if;
 n:=(j.payload->>'cycle')::integer; ord:='moadoom_'||jid::text;
 if n=0 then c.anchor_at:=paid; end if;
 start_at:=public.moadoom_pay_anniversary(c.anchor_at,n); end_at:=public.moadoom_pay_anniversary(c.anchor_at,n+1);
 insert into public.moadoom_pay_ledger(id,contract_id,order_id,payment_cipher,amount,paid_at,period_start,period_end,receipt_url) values(jid,c.id,ord,payment,5990,paid,start_at,end_at,receipt);
 update public.moadoom_pay_contracts set state=case when user_id is null then 'deleting' else 'active' end,anchor_at=c.anchor_at,cycle=n+1,period_start=start_at,period_end=end_at,updated_at=now() where id=c.id;
 update public.moadoom_pay_jobs set state='done',lease_until=null,updated_at=now() where id=jid;
 if c.mode='live' and c.user_id is not null then
   insert into public.moadoom_billing_payments(id,user_id,order_id,amount,status,paid_at) values(jid,c.user_id,ord,5990,'paid',paid);
   insert into public.moadoom_billing_accounts(user_id,status,period_start,period_end,cancel_at_period_end,cancel_requested_at) values(c.user_id,'active',start_at,end_at,c.canceled_at is not null,c.canceled_at)
   on conflict(user_id) do update set status='active',period_start=excluded.period_start,period_end=excluded.period_end,cancel_at_period_end=excluded.cancel_at_period_end,cancel_requested_at=excluded.cancel_requested_at,updated_at=now();
 end if;
end $$;

-- Refund amount is frozen at approval. Administrative refunds require an existing
-- member request; test refunds are restricted to the caller's isolated test ledger.
create function public.moadoom_pay_refund(uid uuid,m text,pid uuid,amount integer,request_id uuid default null) returns uuid
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype; p public.moadoom_pay_ledger%rowtype; jid uuid;
begin
 select * into c from public.moadoom_pay_contracts where id=(select contract_id from public.moadoom_pay_ledger where id=pid) for update;
 select * into p from public.moadoom_pay_ledger where id=pid for update;
 if not found or c.mode<>m then raise exception 'payment unavailable' using errcode='42501'; end if;
 if m='test' then
   if c.user_id<>uid or c.user_id is null or amount<>5990 then raise exception 'payment unavailable' using errcode='42501'; end if;
 else
   if not exists(select 1 from public.moadoom_member_roles where user_id=uid and role in ('owner','admin')) or not exists(select 1 from public.moadoom_billing_refund_requests where id=request_id and payment_id=pid and status in ('requested','processing','resolved')) then raise exception 'admin refund review required' using errcode='42501'; end if;
 end if;
 select id into jid from public.moadoom_pay_jobs where dedupe='refund:'||coalesce(request_id,pid)::text;
 if found then return jid; end if;
 if amount is null or amount<1 or amount>p.amount-p.refunded then raise exception 'invalid refund amount'; end if;
 if exists(select 1 from public.moadoom_pay_jobs where contract_id=c.id and kind in ('charge','refund') and state in ('ready','running','uncertain')) then raise exception 'payment reconciliation pending'; end if;
 perform public.moadoom_pay_cancel(c.user_id,m);
 insert into public.moadoom_pay_jobs(contract_id,kind,dedupe,payload) values(c.id,'refund','refund:'||coalesce(request_id,pid)::text,jsonb_build_object('payment_id',pid,'amount',amount,'prior_refunded',p.refunded,'request_id',request_id,'actor',uid)) returning id into jid;
 if m='live' then update public.moadoom_billing_refund_requests set status='processing' where id=request_id; end if;
 return jid;
end $$;

create function public.moadoom_pay_refunded(jid uuid,total_refunded integer) returns void
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype; j public.moadoom_pay_jobs%rowtype; p public.moadoom_pay_ledger%rowtype;
begin
 select * into c from public.moadoom_pay_contracts where id=(select contract_id from public.moadoom_pay_jobs where id=jid) for update;
 select * into j from public.moadoom_pay_jobs where id=jid for update;
 select * into p from public.moadoom_pay_ledger where id=(j.payload->>'payment_id')::uuid for update;
 if j.state='done' then return; end if;
 if j.kind<>'refund' or total_refunded<>(j.payload->>'prior_refunded')::integer+(j.payload->>'amount')::integer or total_refunded>5990 then raise exception 'refund reconciliation mismatch'; end if;
 update public.moadoom_pay_ledger set refunded=total_refunded,updated_at=now() where id=p.id;
 update public.moadoom_pay_jobs set state='done',lease_until=null,updated_at=now() where id=jid;
 -- Refunding the current period ends only the paid entitlement, not free/admin access.
 if c.period_start=p.period_start then update public.moadoom_pay_contracts set state='ended',period_end=greatest(period_start+interval '1 microsecond',least(period_end,now())),updated_at=now() where id=c.id; end if;
 if c.mode='live' then
   update public.moadoom_billing_payments set refunded_amount=total_refunded,status=case when total_refunded=5990 then 'refunded' else 'partially_refunded' end,updated_at=now() where id=p.id;
   update public.moadoom_billing_refund_requests set status='resolved',processed_at=now() where id=(j.payload->>'request_id')::uuid;
   if c.period_start=p.period_start then update public.moadoom_billing_accounts set status='ended',period_end=greatest(period_start+interval '1 microsecond',least(period_end,now())),cancel_at_period_end=true,updated_at=now() where user_id=c.user_id; end if;
 end if;
end $$;

create function public.moadoom_pay_schedule(m text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype;
begin
 for c in select * from public.moadoom_pay_contracts where mode=m for update skip locked loop
   if c.canceled_at is not null and c.state='active' and c.period_end<=now() then
     update public.moadoom_pay_contracts set state='ended',updated_at=now() where id=c.id;
   end if;
   if c.billing_cipher is not null and not exists(select 1 from public.moadoom_pay_jobs where contract_id=c.id and kind in ('issue','charge') and state in ('ready','running','uncertain')) then
     if c.canceled_at is not null or c.user_id is null or c.state in ('ended','past_due','deleting') then
       insert into public.moadoom_pay_jobs(contract_id,kind,dedupe) values(c.id,'revoke','revoke:'||c.checkout_id::text) on conflict(dedupe) do nothing;
     elsif c.state='active' and c.period_end<=now() and exists(select 1 from public.moadoom_pay_config where mode=m and enabled and renewals_enabled) then
       -- Do not bill many missed months after an outage. Expire for manual recovery.
       if c.period_end<now()-interval '1 day' then
         update public.moadoom_pay_contracts set state='past_due',canceled_at=now(),updated_at=now() where id=c.id;
       else
         insert into public.moadoom_pay_jobs(contract_id,kind,dedupe,payload) values(c.id,'charge','renew:'||c.checkout_id::text||':'||c.cycle::text,jsonb_build_object('cycle',c.cycle)) on conflict(dedupe) do nothing;
       end if;
     end if;
   end if;
 end loop;
 -- Verify current-period payments daily, including cancellations done in Toss UI.
 insert into public.moadoom_pay_jobs(contract_id,kind,dedupe,payload)
 select p.contract_id,'reconcile','reconcile:'||p.id::text||':'||(now() at time zone interval '09:00')::date::text,jsonb_build_object('payment_id',p.id)
 from public.moadoom_pay_ledger p join public.moadoom_pay_contracts pc on pc.id=p.contract_id
 where pc.mode=m and p.refunded<5990 and p.period_end>now() on conflict(dedupe) do nothing;
 return coalesce((select jsonb_agg(x.id) from (select j.id from public.moadoom_pay_jobs j join public.moadoom_pay_contracts pc on pc.id=j.contract_id where pc.mode=m and j.state in ('ready','uncertain','running') and j.next_at<=now() and (j.lease_until is null or j.lease_until<now()) order by j.created_at limit 8)x),'[]');
end $$;

create function public.moadoom_pay_reconciled(jid uuid,total_refunded integer) returns void
language plpgsql security definer set search_path='' as $$
declare c public.moadoom_pay_contracts%rowtype; j public.moadoom_pay_jobs%rowtype; p public.moadoom_pay_ledger%rowtype;
begin
 select * into c from public.moadoom_pay_contracts where id=(select contract_id from public.moadoom_pay_jobs where id=jid) for update;
 select * into j from public.moadoom_pay_jobs where id=jid for update;
 select * into p from public.moadoom_pay_ledger where id=(j.payload->>'payment_id')::uuid for update;
 if j.kind<>'reconcile' or total_refunded<p.refunded or total_refunded>5990 then raise exception 'reconciliation mismatch'; end if;
 if total_refunded>p.refunded then
   update public.moadoom_pay_ledger set refunded=total_refunded,updated_at=now() where id=p.id;
   perform public.moadoom_pay_cancel(c.user_id,c.mode);
   if c.period_start=p.period_start then update public.moadoom_pay_contracts set state='ended',period_end=greatest(period_start+interval '1 microsecond',least(period_end,now())),updated_at=now() where id=c.id; end if;
   if c.mode='live' then
     update public.moadoom_billing_payments set refunded_amount=total_refunded,status=case when total_refunded=5990 then 'refunded' else 'partially_refunded' end,updated_at=now() where id=p.id;
     if total_refunded=5990 then update public.moadoom_billing_refund_requests set status='resolved',processed_at=now() where payment_id=p.id and status in ('requested','processing'); end if;
     if c.period_start=p.period_start then update public.moadoom_billing_accounts set status='ended',period_end=greatest(period_start+interval '1 microsecond',least(period_end,now())),cancel_at_period_end=true,updated_at=now() where user_id=c.user_id; end if;
   end if;
 end if;
 update public.moadoom_pay_jobs set state='done',lease_until=null,updated_at=now() where id=jid;
end $$;

-- Bounded retention; unresolved PG operations and active keys must be reconciled
-- before any record is eligible. Test-only records never enter the live ledger.
create function public.moadoom_pay_cleanup() returns integer
language plpgsql security definer set search_path='' as $$
declare removed integer;
begin
 delete from public.moadoom_pay_contracts c where c.billing_cipher is null and c.state in ('ended','canceled','deleting','past_due')
 and c.updated_at < now()-case when c.mode='test' then interval '90 days' else interval '5 years' end
 and not exists(select 1 from public.moadoom_pay_jobs j where j.contract_id=c.id and j.state in ('ready','running','uncertain'));
 get diagnostics removed=row_count;
 delete from public.moadoom_billing_refund_requests where coalesce(processed_at,created_at)<now()-interval '5 years' and status in ('resolved','rejected');
 delete from public.moadoom_billing_events where created_at<now()-interval '5 years';
 delete from public.moadoom_billing_payments p where p.updated_at<now()-interval '5 years' and not exists(select 1 from public.moadoom_billing_refund_requests r where r.payment_id=p.id);
 return removed;
end $$;

create function public.moadoom_pay_revoked(jid uuid) returns void
language plpgsql security definer set search_path='' as $$
begin
 update public.moadoom_pay_contracts set billing_cipher=null,updated_at=now() where id=(select contract_id from public.moadoom_pay_jobs where id=jid and kind='revoke');
 update public.moadoom_pay_jobs set state='done',lease_until=null,updated_at=now() where id=jid and kind='revoke';
end $$;

create function public.moadoom_pay_status(uid uuid,m text) returns jsonb
language sql stable security definer set search_path='' as $$
 select jsonb_build_object('mode',m,'amount',5990,'payments_enabled',coalesce((select enabled from public.moadoom_pay_config where mode=m),false),
 'subscription',(select jsonb_build_object('status',c.state,'period_start',c.period_start,'period_end',c.period_end,'cancel_at_period_end',c.canceled_at is not null) from public.moadoom_pay_contracts c where user_id=uid and mode=m),
 'payments',coalesce((select jsonb_agg(row) from (select jsonb_build_object('id',p.id,'order_id',p.order_id,'amount',p.amount,'refunded_amount',p.refunded,'paid_at',p.paid_at,'receipt_url',p.receipt_url) row from public.moadoom_pay_ledger p join public.moadoom_pay_contracts c on c.id=p.contract_id where c.user_id=uid and c.mode=m order by p.paid_at desc limit 20)x),'[]'),
 'pending',exists(select 1 from public.moadoom_pay_jobs j join public.moadoom_pay_contracts c on c.id=j.contract_id where c.user_id=uid and c.mode=m and j.state in ('ready','running','uncertain')))
$$;

-- Preserve ordinary member cancellation RPC and use the same engine lock.
alter function public.moadoom_my_billing() rename to moadoom_my_billing_management_v1;
revoke all on function public.moadoom_my_billing_management_v1() from public,anon,authenticated;
create function public.moadoom_my_billing() returns jsonb
language sql stable security definer set search_path='' as $$
 select public.moadoom_my_billing_management_v1()||jsonb_build_object('payments_enabled',coalesce((select enabled from public.moadoom_pay_config where mode='live'),false))
$$;
revoke all on function public.moadoom_my_billing() from public,anon;
grant execute on function public.moadoom_my_billing() to authenticated;
create or replace function public.moadoom_cancel_billing() returns jsonb
language plpgsql security definer set search_path='' as $$
declare me uuid:=public.moadoom_billing_member(); canceled jsonb;
begin
 canceled:=public.moadoom_pay_cancel(me,'live');
 update public.moadoom_billing_accounts set cancel_at_period_end=true,cancel_requested_at=coalesce(cancel_requested_at,now()),updated_at=now() where user_id=me and not cancel_at_period_end;
 if found then insert into public.moadoom_billing_events(user_id,event) values(me,'cancel_requested'); end if;
 return public.moadoom_my_billing()||jsonb_build_object('inflight',canceled->'inflight');
end $$;

-- Only verified LIVE paid periods participate. Legacy grants are never overwritten.
create or replace function public.moadoom_my_entitlement() returns jsonb
language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid(); role_name text; sub jsonb; a public.moadoom_billing_accounts%rowtype;
begin
 if me is null then raise exception 'authentication required' using errcode='28000'; end if;
 perform public.moadoom_ensure_signup_trial(me);
 role_name:=public.moadoom_role_of(me); sub:=public.moadoom_subscription_state(me);
 select * into a from public.moadoom_billing_accounts where user_id=me and status='active' and period_start<=now() and period_end>now();
 if found and sub->>'status'<>'suspended' and not(sub->>'status'='active' and (sub->>'kind'='lifetime' or (sub->>'ends_at')::timestamptz>=a.period_end)) then
   sub:=jsonb_build_object('kind','term','plan','MONTHLY_5990','status','active','starts_at',a.period_start,'ends_at',a.period_end,'suspended_at',null,'server_now',now(),'remaining_seconds',greatest(0,floor(extract(epoch from(a.period_end-now())))),'days_left',ceil(extract(epoch from(a.period_end-now()))/86400),'trial_started_at',sub->'trial_started_at');
 end if;
 return jsonb_build_object('user_id',me,'role',role_name,'subscription',sub,'effective_status',case when role_name='owner' then 'active' else sub->>'status' end,'server_now',now());
end $$;

-- Stop renewal before an account is deleted. Keep only encrypted provider material
-- needed to revoke/reconcile in-flight operations. No contact/profile copy.
create function public.moadoom_pay_account_deleting() returns trigger
language plpgsql security definer set search_path='' as $$
begin
 perform public.moadoom_pay_cancel(old.id,'test'); perform public.moadoom_pay_cancel(old.id,'live');
 update public.moadoom_pay_contracts set state='deleting',canceled_at=coalesce(canceled_at,now()),updated_at=now() where user_id=old.id;
 return old;
end $$;
create trigger moadoom_pay_before_delete before delete on auth.users for each row execute function public.moadoom_pay_account_deleting();

-- Revoke PUBLIC's default EXECUTE on every new private service function.
do $$ declare r record; begin
 for r in select p.oid::regprocedure sig from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and p.proname like 'moadoom_pay_%' loop
   execute format('revoke all on function %s from public,anon,authenticated',r.sig);
   execute format('grant execute on function %s to service_role',r.sig);
 end loop;
end $$;
commit;
