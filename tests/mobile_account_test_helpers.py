"""Explicit synthetic central identity for existing LAN protocol tests only."""
import io,json
from fastapi.testclient import TestClient as RealTestClient
from lan_sync.app import create_app as real_create_app
from lan_sync.account_auth import AccountIdentity,MobileAccountVerifier
ISSUER="https://fixture.supabase.co/auth/v1"
SUBJECT="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TOKEN="synthetic-central-access-token-for-tests"
KEY="sb_publishable_synthetic_client_key_for_tests_only"
class Response(io.BytesIO):
    status=200
def verifier(subject=SUBJECT, returned_subject=None):
    def transport(request,timeout):
        if request.get_header("Authorization") != "Bearer "+TOKEN:
            import urllib.error
            raise urllib.error.HTTPError(request.full_url,401,"Unauthorized",{},None)
        return Response(json.dumps({"id":returned_subject or subject,"email_confirmed_at":"2026-01-01"}).encode())
    return MobileAccountVerifier(AccountIdentity(ISSUER,subject),KEY,transport=transport)
def create_app(*args,**kwargs):
    kwargs.setdefault("account_verifier",verifier())
    return real_create_app(*args,**kwargs)
class TestClient(RealTestClient):
    __test__=False
    def __init__(self,*args,**kwargs):
        headers=dict(kwargs.pop("headers",{}) or {})
        headers.setdefault("X-Moadoom-Account-Token",TOKEN)
        super().__init__(*args,headers=headers,**kwargs)
