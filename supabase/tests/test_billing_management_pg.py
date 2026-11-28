"""Disposable local PostgreSQL only; never connects to the hosted project."""
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pgserver
import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[1]
PGDATA = Path(os.environ['MOADOOM_BILLING_QA_PGDATA']).resolve()
DENIED = (psycopg.errors.InsufficientPrivilege, psycopg.errors.InvalidAuthorizationSpecification)

@pytest.fixture(scope='session')
def server():
    assert 'billing' in str(PGDATA).lower() and PGDATA.name == 'pgdata'
    PGDATA.parent.mkdir(parents=True, exist_ok=True)
    srv = pgserver.get_server(str(PGDATA).replace('\\','/'), cleanup_mode='stop')
    yield srv
    srv.cleanup()

@pytest.fixture
def db(server):
    name = 'billing_qa_' + uuid.uuid4().hex[:12]
    admin = server.get_uri()
    with psycopg.connect(admin, autocommit=True) as c: c.execute('create database ' + name)
    uri = admin.rsplit('/',1)[0] + '/' + name
    with psycopg.connect(uri,autocommit=True) as c:
        c.execute((ROOT/'tests/supabase_shim.sql').read_text(encoding='utf-8'))
        c.execute((ROOT/'migrations/20261103000000_moadoom_central_entitlements.sql').read_text(encoding='utf-8'))
        c.execute((ROOT/'migrations/20261129000000_billing_management.sql').read_text(encoding='utf-8'))
    yield uri
    with psycopg.connect(admin,autocommit=True) as c: c.execute('drop database ' + name + ' with (force)')

def sql(db,query,params=()):
    with psycopg.connect(db,autocommit=True) as c:
        cur=c.execute(query,params)
        return cur.fetchall() if cur.description else None

def user(db,confirmed=True):
    uid=uuid.uuid4()
    sql(db,'insert into auth.users(id,email,email_confirmed_at) values(%s,%s,%s)',
        (uid,str(uid)+'@example.test','now()' if confirmed else None))
    return uid

def rpc(db,uid,query,params=()):
    with psycopg.connect(db) as c:
        c.execute('set local role '+('authenticated' if uid else 'anon'))
        c.execute("select set_config('request.jwt.claims',%s,true)",(json.dumps({'sub':str(uid)} if uid else {}),))
        cur=c.execute(query,params)
        return cur.fetchall() if cur.description else None

def snapshot(db,uid): return rpc(db,uid,'select public.moadoom_my_billing()')[0][0]

def paid(db,uid,status='paid',refund=0):
    pid=uuid.uuid4()
    sql(db,"insert into public.moadoom_billing_payments(id,user_id,order_id,amount,status,refunded_amount,paid_at) values(%s,%s,%s,5990,%s,%s,now())",
        (pid,uid,'qa_'+str(pid),status,refund))
    return pid

def subscribe(db,uid):
    sql(db,"insert into public.moadoom_billing_accounts(user_id,status,period_start,period_end) values(%s,'active',now(),now()+interval '1 month')",(uid,))

def refund(db,uid,pid): return rpc(db,uid,"select public.moadoom_request_billing_refund(%s,'unused')",(pid,))[0][0]

def test_authenticated_ownership_and_empty_state(db):
    a,b=user(db),user(db)
    empty=snapshot(db,a)
    assert empty['payments_enabled'] is False and empty['subscription']['status']=='none'
    assert empty['payments']==[] and empty['amount']==5990
    pid=paid(db,b)
    assert snapshot(db,a)['payments']==[]
    assert snapshot(db,b)['payments'][0]['id']==str(pid)
    for uid in (None,user(db,False)):
        with pytest.raises(DENIED): snapshot(db,uid)

@pytest.mark.parametrize('table',['accounts','payments','refund_requests','events'])
def test_direct_member_reads_and_writes_are_denied(db,table):
    a=user(db)
    for query in (f'select * from public.moadoom_billing_{table}',f'delete from public.moadoom_billing_{table}'):
        with pytest.raises(DENIED): rpc(db,a,query)

def test_cancel_is_idempotent_and_preserves_paid_period_and_existing_entitlement(db):
    a=user(db); subscribe(db,a); paid(db,a)
    before=sql(db,'select to_jsonb(s) from public.moadoom_subscriptions s where user_id=%s',(a,))[0][0]
    end=snapshot(db,a)['subscription']['period_end']
    for _ in range(2):
        result=rpc(db,a,'select public.moadoom_cancel_billing()')[0][0]
        assert result['subscription']['cancel_at_period_end'] is True
        assert result['subscription']['period_end']==end
        assert result['subscription']['can_cancel'] is False
        assert result['payments'][0]['status']=='paid'
    assert sql(db,'select to_jsonb(s) from public.moadoom_subscriptions s where user_id=%s',(a,))[0][0]==before
    assert sql(db,"select count(*) from public.moadoom_billing_events where event='cancel_requested'")[0][0]==1

def test_cancel_does_not_create_a_subscription_for_free_member(db):
    a=user(db)
    assert rpc(db,a,'select public.moadoom_cancel_billing()')[0][0]['subscription']['status']=='none'
    assert sql(db,'select count(*) from public.moadoom_billing_accounts')[0][0]==0

def test_refund_is_receipt_only_and_rejects_other_users_payment(db):
    a,b=user(db),user(db); pid=paid(db,a)
    with pytest.raises(DENIED): refund(db,b,pid)
    result=refund(db,a,pid)
    assert result['billing']['payments'][0]['refunded_amount']==0
    assert result['billing']['payments'][0]['status']=='paid'
    assert result['billing']['payments'][0]['can_request_refund'] is False
    assert result['billing']['refund_requests'][0]['status']=='requested'
    assert snapshot(db,b)['refund_requests']==[]

def test_concurrent_cancel_and_refund_requests_are_deduplicated(db):
    a=user(db);subscribe(db,a);pid=paid(db,a)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(lambda _: refund(db,a,pid),range(4)))
        list(pool.map(lambda _: rpc(db,a,'select public.moadoom_cancel_billing()'),range(4)))
    assert len({r['request_id'] for r in results})==1
    assert sql(db,'select count(*) from public.moadoom_billing_refund_requests')[0][0]==1
    assert sql(db,'select count(*) from public.moadoom_billing_events')[0][0]==2

def test_bad_reason_and_already_refunded_payment_are_rejected(db):
    a=user(db);pid=paid(db,a,'refunded',5990)
    with pytest.raises(psycopg.errors.InvalidParameterValue): refund(db,a,pid)
    pid=paid(db,a)
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        rpc(db,a,'select public.moadoom_request_billing_refund(%s,%s)',(pid,'arbitrary free text'))
    assert sql(db,'select count(*) from public.moadoom_billing_refund_requests')[0][0]==0

def test_only_admin_roles_can_see_refund_queue(db):
    member,admin=user(db),user(db);refund(db,member,paid(db,member))
    with pytest.raises(DENIED): rpc(db,member,'select public.moadoom_admin_billing_refunds()')
    sql(db,"insert into public.moadoom_member_roles(user_id,role,granted_by) values(%s,'admin','synthetic QA')",(admin,))
    rows=rpc(db,admin,'select public.moadoom_admin_billing_refunds()')[0][0]
    assert len(rows)==1 and rows[0]['user_id']==str(member)

def test_account_deletion_removes_subscription_and_unlinks_minimal_ledger(db):
    a=user(db);subscribe(db,a);pid=paid(db,a);refund(db,a,pid)
    sql(db,'delete from auth.users where id=%s',(a,))
    assert sql(db,'select count(*) from public.moadoom_billing_accounts')[0][0]==0
    assert sql(db,'select user_id from public.moadoom_billing_payments')[0][0] is None
    assert sql(db,'select user_id from public.moadoom_billing_refund_requests')[0][0] is None
    assert sql(db,'select user_id from public.moadoom_billing_events')[0][0] is None

def test_payment_status_amount_constraints_reject_false_refund(db):
    a=user(db)
    with pytest.raises(psycopg.errors.CheckViolation): paid(db,a,'refunded',0)
