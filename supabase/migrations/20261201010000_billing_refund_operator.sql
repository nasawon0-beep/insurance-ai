begin;
create or replace function public.moadoom_admin_billing_refunds() returns jsonb
language plpgsql stable security definer set search_path='' as $$
begin
 perform public.moadoom_require_role(array['owner','admin']);
 return coalesce((select jsonb_agg(x.row order by x.created_at,x.id) from (
  select r.id,r.created_at,jsonb_build_object('id',r.id,'payment_id',p.id,'user_id',r.user_id,'email',u.email,
   'order_id',p.order_id,'amount',p.amount,'refunded_amount',p.refunded_amount,'payment_status',p.status,
   'paid_at',p.paid_at,'reason',r.reason,'status',r.status,'created_at',r.created_at,
   'runtime_supported',exists(select 1 from public.moadoom_pay_ledger l where l.id=p.id)) as row
  from public.moadoom_billing_refund_requests r join public.moadoom_billing_payments p on p.id=r.payment_id
  left join auth.users u on u.id=r.user_id where r.status in ('requested','processing') order by r.created_at,r.id limit 100)x),'[]'::jsonb);
end $$;
revoke all on function public.moadoom_admin_billing_refunds() from public,anon;
grant execute on function public.moadoom_admin_billing_refunds() to authenticated;
commit;
