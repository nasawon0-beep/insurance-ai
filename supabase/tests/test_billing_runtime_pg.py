"""Real PostgreSQL transaction/race tests on disposable synthetic databases."""
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
import pytest
import psycopg
from test_billing_management_pg import server, db as base_db, sql, user, rpc, snapshot, subscribe
from pathlib import Path

@pytest.fixture
def db(base_db):
    with psycopg.connect(base_db,autocommit=True) as c:
        c.execute(Path(__file__).resolve().parents[1].joinpath('migrations/20261201000000_billing_runtime.sql').read_text(encoding='utf-8'))
        c.execute(Path(__file__).resolve().parents[1].joinpath('migrations/20261201010000_billing_refund_operator.sql').read_text(encoding='utf-8'))
        c.execute(Path(__file__).resolve().parents[1].joinpath('migrations/20261201020000_billing_renewal_pause.sql').read_text(encoding='utf-8'))
        c.execute(Path(__file__).resolve().parents[1].joinpath('migrations/20261203000000_billing_operational_readiness.sql').read_text(encoding='utf-8'))
    sql(base_db,"update moadoom_pay_config set enabled=true,renewals_enabled=true")
    return base_db

def call(db,name,**args):
    names=','.join(k+'=>%s' for k in args)
    return sql(db,'select public.'+name+'('+names+')',tuple(args.values()))[0][0]

def begin(db,uid,mode='test'):
    sql(db,'insert into moadoom_pay_testers values(%s) on conflict do nothing',(uid,))
    return call(db,'moadoom_pay_begin',uid=uid,m=mode)

def issue(db,uid,mode='test'):
    b=begin(db,uid,mode)
    j=call(db,'moadoom_pay_auth',uid=uid,m=mode,checkout=b['state'],customer=b['customerKey'],cipher='encrypted-auth',auth_hash='a'*64)
    assert call(db,'moadoom_pay_claim',jid=j)
    c=call(db,'moadoom_pay_issued',jid=j,billing='encrypted-billing')
    return c

def paid(db,uid,mode='test',when='2026-12-01T09:00:00+09:00'):
    c=issue(db,uid,mode)
    assert call(db,'moadoom_pay_claim',jid=c)
    call(db,'moadoom_pay_paid',jid=c,paid=when,payment='encrypted-payment',receipt=None)
    return c

def test_service_surface_and_test_allowlist(db):
    a=user(db)
    with pytest.raises(psycopg.Error):call(db,'moadoom_pay_begin',uid=a,m='test')
    b=begin(db,a)
    with pytest.raises(psycopg.Error):rpc(db,a,'select moadoom_pay_begin(%s,\'test\')',(a,))
    for name in ['config','testers','contracts','jobs','ledger']:
        with pytest.raises(psycopg.Error):rpc(db,a,'select * from moadoom_pay_'+name)
    assert begin(db,a)==b

def test_checkout_availability_and_member_failure_notice(db):
    a=user(db);begin(db,a,'live')
    assert call(db,'moadoom_pay_status',uid=a,m='live')['can_begin']
    j=issue(db,a,'live')
    assert not call(db,'moadoom_pay_status',uid=a,m='live')['can_begin']
    assert snapshot(db,a)['processing']
    call(db,'moadoom_pay_claim',jid=j)
    call(db,'moadoom_pay_retry',jid=j,definite=True,code='REJECT_CARD_COMPANY')
    value=snapshot(db,a)
    assert value['runtime_status']=='past_due' and not value['processing']
    assert value['payments']==[]
    b=user(db)
    assert snapshot(db,b)['runtime_status'] is None

def test_health_is_operator_only_and_heartbeat_service_only(db):
    a=user(db)
    for uid in [None,a]:
        with pytest.raises(psycopg.Error):rpc(db,uid,'select moadoom_admin_pay_health()')
    with pytest.raises(psycopg.Error):rpc(db,a,"select moadoom_pay_heartbeat('test',0,false)")
    sql(db,"insert into moadoom_member_roles(user_id,role,granted_by) values(%s,'owner','qa')",(a,))
    call(db,'moadoom_pay_heartbeat',m='test',processed=0,pending=False)
    value=rpc(db,a,'select moadoom_admin_pay_health()')[0][0]
    assert not next(m for m in value['modes'] if m['mode']=='test')['worker_stale']
    sql(db,"update moadoom_pay_worker_health set completed_at=now()-interval '16 minutes'")
    value=rpc(db,a,'select moadoom_admin_pay_health()')[0][0]
    assert next(m for m in value['modes'] if m['mode']=='test')['worker_stale']

def test_state_bound_to_member_and_first_callback(db):
    a,b=user(db),user(db);s=begin(db,a)
    for uid,customer in [(b,s['customerKey']),(a,'different')]:
        with pytest.raises(psycopg.Error):call(db,'moadoom_pay_auth',uid=uid,m='test',checkout=s['state'],customer=customer,cipher='encrypted',auth_hash='a'*64)
    kwargs=dict(uid=a,m='test',checkout=s['state'],customer=s['customerKey'],cipher='encrypted',auth_hash='a'*64)
    j=call(db,'moadoom_pay_auth',**kwargs)
    assert call(db,'moadoom_pay_auth',**kwargs)==j
    with pytest.raises(psycopg.Error):call(db,'moadoom_pay_auth',**{**kwargs,'auth_hash':'b'*64})

def test_concurrent_claim_and_approval_idempotency(db):
    a=user(db);j=issue(db,a)
    with ThreadPoolExecutor(2) as pool:claims=list(pool.map(lambda _:call(db,'moadoom_pay_claim',jid=j),range(2)))
    assert sum(c is not None for c in claims)==1
    for _ in range(2):call(db,'moadoom_pay_paid',jid=j,paid='2026-12-01T09:00:00+09:00',payment='encrypted',receipt=None)
    assert sql(db,'select count(*) from moadoom_pay_ledger')[0][0]==1
    assert snapshot(db,a)['payments']==[]
    assert rpc(db,a,'select moadoom_my_entitlement()')[0][0]['subscription']['plan']=='TRIAL'

def test_cancel_before_claim_blocks_charge(db):
    a=user(db);j=issue(db,a)
    assert call(db,'moadoom_pay_cancel',uid=a,m='test')['inflight'] is False
    assert call(db,'moadoom_pay_claim',jid=j) is None
    assert not call(db,'moadoom_pay_status',uid=a,m='test')['payments']

def test_cancel_during_unknown_charge_reconciles_same_job(db):
    a=user(db);j=issue(db,a);call(db,'moadoom_pay_claim',jid=j)
    assert call(db,'moadoom_pay_cancel',uid=a,m='test')['inflight'] is True
    call(db,'moadoom_pay_retry',jid=j,definite=False,code='NETWORK_UNKNOWN')
    sql(db,"update moadoom_pay_jobs set next_at=now() where id=%s",(j,))
    assert call(db,'moadoom_pay_claim',jid=j)['job']['id']==str(j)
    call(db,'moadoom_pay_paid',jid=j,paid='2026-12-01T09:00:00+09:00',payment='encrypted',receipt=None)
    assert call(db,'moadoom_pay_status',uid=a,m='test')['subscription']['cancel_at_period_end']

def test_anniversary_leap_and_month_end(db):
    for anchor,n,day in [('2028-01-31T09:00+09:00',1,'2028-02-29'),('2028-01-31T09:00+09:00',2,'2028-03-31'),('2027-01-31T09:00+09:00',1,'2027-02-28')]:
        value=sql(db,"select (moadoom_pay_anniversary(%s,%s) at time zone interval '09:00')::date",(anchor,n))[0][0]
        assert str(value)==day

def test_live_entitlement_and_refund_preserve_legacy(db):
    a=user(db);pid=paid(db,a,'live','now()')
    before=rpc(db,a,'select moadoom_my_entitlement()')[0][0]
    assert before['subscription']['plan']=='MONTHLY_5990'
    owner=user(db);sql(db,"insert into moadoom_member_roles(user_id,role,granted_by) values(%s,'owner','qa')",(owner,))
    req=rpc(db,a,"select moadoom_request_billing_refund(%s,'unused')",(pid,))[0][0]['request_id']
    with pytest.raises(psycopg.Error):call(db,'moadoom_pay_refund',uid=a,m='live',pid=pid,amount=5990,request_id=req)
    j=call(db,'moadoom_pay_refund',uid=owner,m='live',pid=pid,amount=5990,request_id=req)
    call(db,'moadoom_pay_claim',jid=j)
    with pytest.raises(psycopg.Error):call(db,'moadoom_pay_refunded',jid=j,total_refunded=5900)
    call(db,'moadoom_pay_refunded',jid=j,total_refunded=5990)
    assert snapshot(db,a)['payments'][0]['status']=='refunded'
    assert rpc(db,a,'select moadoom_my_entitlement()')[0][0]['subscription']['plan']=='TRIAL'

def test_delete_stops_renewal_and_queues_revoke(db):
    a=user(db);paid(db,a)
    sql(db,'delete from auth.users where id=%s',(a,))
    ids=call(db,'moadoom_pay_schedule',m='test')
    claims=[call(db,'moadoom_pay_claim',jid=j) for j in ids]
    assert 'revoke' in [c['job']['kind'] for c in claims]
    assert 'charge' not in [c['job']['kind'] for c in claims]
    assert all(c['contract']['user_id'] is None and c['email'] is None for c in claims)

def test_renewal_created_once_and_cancel_suppresses(db):
    a=user(db);paid(db,a,when='now()')
    sql(db,"update moadoom_pay_contracts set period_end=now()-interval '1 minute' where user_id=%s",(a,))
    one=call(db,'moadoom_pay_schedule',m='test');two=call(db,'moadoom_pay_schedule',m='test')
    assert one==two
    renew=sql(db,"select id from moadoom_pay_jobs where kind='charge' and state='ready'")[0][0]
    call(db,'moadoom_pay_cancel',uid=a,m='test')
    assert call(db,'moadoom_pay_claim',jid=renew) is None

def test_no_reissue_after_idempotency_window(db):
    a=user(db);j=issue(db,a)
    sql(db,"update moadoom_pay_jobs set first_attempt_at=now()-interval '15 days',state='uncertain' where id=%s",(j,))
    assert call(db,'moadoom_pay_claim',jid=j) is None
    assert sql(db,'select error_code from moadoom_pay_jobs where id=%s',(j,))[0][0]=='manual_reconciliation_required'

def test_external_refund_reconciliation_and_duplicate_status(db):
    a=user(db);pid=paid(db,a,'live','now()')
    call(db,'moadoom_pay_schedule',m='live')
    j=sql(db,"select id from moadoom_pay_jobs where kind='reconcile'")[0][0]
    call(db,'moadoom_pay_claim',jid=j)
    call(db,'moadoom_pay_reconciled',jid=j,total_refunded=5990)
    call(db,'moadoom_pay_reconciled',jid=j,total_refunded=5990)
    assert snapshot(db,a)['payments'][0]['refunded_amount']==5990
    assert rpc(db,a,'select moadoom_my_entitlement()')[0][0]['subscription']['plan']=='TRIAL'

def test_test_retention_only_after_key_revoked(db):
    a=user(db);paid(db,a,'test','now()')
    call(db,'moadoom_pay_cancel',uid=a,m='test')
    sql(db,"update moadoom_pay_contracts set state='ended',updated_at=now()-interval '91 days'")
    assert call(db,'moadoom_pay_cleanup')==0
    sql(db,'update moadoom_pay_contracts set billing_cipher=null')
    assert call(db,'moadoom_pay_cleanup')==1

def test_pausing_renewals_blocks_already_queued_new_charge(db):
    a=user(db);paid(db,a,when='now()')
    sql(db,"update moadoom_pay_contracts set period_end=now()-interval '1 minute' where user_id=%s",(a,))
    call(db,'moadoom_pay_schedule',m='test')
    j=sql(db,"select id from moadoom_pay_jobs where kind='charge' and state='ready'")[0][0]
    sql(db,"update moadoom_pay_config set renewals_enabled=false where mode='test'")
    assert call(db,'moadoom_pay_claim',jid=j) is None
    assert sql(db,'select count(*) from moadoom_pay_ledger')[0][0]==1
