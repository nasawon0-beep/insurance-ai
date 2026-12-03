"""Verify mobile account identity against the PC's trusted central Auth project."""
from dataclasses import dataclass
import json
import os
import re
import urllib.error
import urllib.request
from uuid import UUID


class AccountProofError(Exception):
    pass


class AccountProofUnavailable(Exception):
    pass


@dataclass(frozen=True)
class AccountIdentity:
    issuer: str
    subject: str

    def __post_init__(self):
        if not re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co/auth/v1", self.issuer):
            raise ValueError("invalid account issuer")
        if str(UUID(self.subject)) != self.subject:
            raise ValueError("invalid account subject")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class MobileAccountVerifier:
    def __init__(self, identity: AccountIdentity, publishable_key: str, *, transport=None):
        if not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]{20,}", publishable_key):
            raise ValueError("public central client key required")
        self.identity = identity
        self._publishable_key = publishable_key
        self._transport = transport or urllib.request.build_opener(_NoRedirect()).open

    @classmethod
    def from_environment(cls):
        try:
            return cls(AccountIdentity(os.environ["MOADOOM_ACCOUNT_ISSUER"], os.environ["MOADOOM_ACCOUNT_SUBJECT"]),
                       os.environ["MOADOOM_CENTRAL_PUBLISHABLE_KEY"])
        except (KeyError, TypeError, ValueError):
            return None

    def verify(self, token: str | None) -> AccountIdentity:
        if not isinstance(token, str) or not 20 <= len(token) <= 16384 or re.search(r"\s", token):
            raise AccountProofError("account_login_required")
        request = urllib.request.Request(self.identity.issuer + "/user", headers={
            "Authorization": "Bearer " + token,
            "apikey": self._publishable_key,
            "Accept": "application/json",
        })
        try:
            with self._transport(request, timeout=8) as response:
                if response.status != 200:
                    raise AccountProofUnavailable("account_verification_unavailable")
                raw = response.read(65537)
                if len(raw) > 65536:
                    raise AccountProofUnavailable("account_verification_unavailable")
                user = json.loads(raw)
        except urllib.error.HTTPError as error:
            if error.code in (400, 401, 403):
                raise AccountProofError("account_login_required") from None
            raise AccountProofUnavailable("account_verification_unavailable") from None
        except (OSError, ValueError, urllib.error.URLError):
            raise AccountProofUnavailable("account_verification_unavailable") from None
        if not isinstance(user, dict) or user.get("id") != self.identity.subject:
            raise AccountProofError("pc_account_mismatch")
        if not user.get("email_confirmed_at"):
            raise AccountProofError("account_email_not_confirmed")
        return self.identity
