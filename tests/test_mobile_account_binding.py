"""Real LAN auth guards, with only the central HTTPS response synthesized."""
import io,json,urllib.error,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'local-engine'))
import pytest
from fastapi.testclient import TestClient
from lan_sync.app import create_app
from lan_sync.account_auth import AccountIdentity,MobileAccountVerifier,AccountProofError,AccountProofUnavailable
from mobile_account_test_helpers import verifier,TOKEN,KEY,ISSUER,SUBJECT

B='bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
INSTANCE='0123456789abcdef0123456789abcdef'
HEADER={'X-Moadoom-Account-Token':TOKEN}

def setup(tmp_path,v=None):
    app=create_app(tmp_path/'fixture.sqlite3',enable_production_bridge=False,pc_instance_id=INSTANCE,account_verifier=v)
    return app.state.sync_store,TestClient(app,base_url='https://fixture')

def pair(store,client,headers=HEADER):
    code=store.create_pairing_code('Synthetic PC')
    return code,client.post('/v1/pair',headers=headers,json={'code':code.code,'device_name':'Phone'})

def test_missing_pc_configuration_fails_closed(tmp_path,monkeypatch):
    for key in ['MOADOOM_ACCOUNT_ISSUER','MOADOOM_ACCOUNT_SUBJECT','MOADOOM_CENTRAL_PUBLISHABLE_KEY']:
        monkeypatch.delenv(key,raising=False)
    store,client=setup(tmp_path)
    assert pair(store,client)[1].status_code==503

def test_missing_phone_login_does_not_consume_code(tmp_path):
    store,client=setup(tmp_path,verifier())
    code,response=pair(store,client,{})
    assert response.status_code==401
    assert client.post('/v1/pair',headers=HEADER,json={'code':code.code,'device_name':'Phone'}).status_code==200

def test_wrong_account_does_not_register_or_consume_code(tmp_path):
    store,client=setup(tmp_path,verifier(returned_subject=B))
    code,response=pair(store,client)
    assert response.status_code==403 and response.json()['detail']=='pc_account_mismatch'
    assert store.list_devices()==[]
    store.pair_device(code.code,'correct account later','fixture',account_identity=AccountIdentity(ISSUER,SUBJECT))

def test_bound_device_survives_restart_but_not_account_change(tmp_path):
    store,client=setup(tmp_path,verifier())
    _,response=pair(store,client)
    body=response.json();assert body['account_subject']==SUBJECT
    headers={'Authorization':'Bearer '+body['token']}
    assert client.post('/v1/sync',headers=headers,json={}).status_code==200
    store.close()
    store,client=setup(tmp_path,verifier(B))
    assert client.post('/v1/sync',headers=headers,json={}).status_code==401
    store.close()
    store,client=setup(tmp_path,verifier())
    assert client.post('/v1/sync',headers=headers,json={}).status_code==200

def test_legacy_token_cannot_read_before_same_account_bind(tmp_path):
    store,client=setup(tmp_path,verifier())
    code=store.create_pairing_code('PC');phone=store.pair_device(code.code,'Legacy','fixture')
    headers={'Authorization':'Bearer '+phone.token}
    result=client.post('/v1/sync',headers=headers,json={})
    assert result.status_code==401 and result.json()['detail']=='account_binding_required'
    assert client.post('/v1/account/bind',headers=headers,json={}).status_code==401
    assert client.post('/v1/account/bind',headers={**headers,**HEADER},json={}).status_code==200
    assert client.post('/v1/sync',headers=headers,json={}).status_code==200

def test_network_failure_preserves_registration_code(tmp_path):
    def offline(*args,**kwargs): raise OSError('offline')
    v=MobileAccountVerifier(AccountIdentity(ISSUER,SUBJECT),KEY,transport=offline)
    store,client=setup(tmp_path,v)
    code,result=pair(store,client)
    assert result.status_code==503
    assert store.pair_device(code.code,'Phone','fixture').device_id

def test_central_verifier_fixed_destination_and_no_token_persistence(tmp_path):
    seen=[]
    class Response(io.BytesIO): status=200
    def transport(request,timeout):
        seen.append((request.full_url,request.get_header('Authorization'),timeout))
        return Response(json.dumps({'id':SUBJECT,'email_confirmed_at':'today'}).encode())
    v=MobileAccountVerifier(AccountIdentity(ISSUER,SUBJECT),KEY,transport=transport)
    store,client=setup(tmp_path,v)
    assert pair(store,client)[1].status_code==200
    assert seen==[(ISSUER+'/user','Bearer '+TOKEN,8)]
    store.close()
    assert TOKEN.encode() not in (tmp_path/'fixture.sqlite3').read_bytes()

@pytest.mark.parametrize('token',[None,'short','a '*20,'x'*16385])
def test_malformed_proof_never_calls_central(token):
    def forbidden(*args,**kwargs): raise AssertionError('must not call network')
    with pytest.raises(AccountProofError):
        MobileAccountVerifier(AccountIdentity(ISSUER,SUBJECT),KEY,transport=forbidden).verify(token)
