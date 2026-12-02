"""User-present, single-customer reads outside the offline sync log."""
import base64
import secrets
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Header, HTTPException, Request

from database import repo
from .store import AuthError, PairingRateLimitError, ValidationError


def _key(encoded):
    if not isinstance(encoded, str) or len(encoded) > 180:
        raise ValueError("invalid key")
    key = serialization.load_der_public_key(base64.b64decode(encoded, validate=True))
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("invalid key")
    return key


def add_profile_reads(app, store, auth):
    challenges = {}

    def authorize(header):
        ctx = auth(header)
        if store.business_sync_held():
            raise HTTPException(409, "business_reset_sync_hold")
        return ctx

    @app.post("/v1/profile-read/enroll")
    async def enroll(request: Request, authorization: str | None = Header(default=None)):
        ctx = authorize(authorization)
        data = await request.json()
        try:
            _key(data["key"])
            store.bind_profile_key(ctx, str(data["code"]), data["key"], request.client.host if request.client else "unknown")
        except PairingRateLimitError as exc:
            raise HTTPException(429, "retry later", headers={"Retry-After": str(exc.retry_after)}) from exc
        except (ValueError, TypeError, KeyError, AuthError, ValidationError):
            raise HTTPException(403, "enrollment denied") from None
        challenges.pop(ctx.device_id, None)
        return {"enrolled": True}

    def check_key(ctx, encoded):
        stored = store.conn.execute("SELECT profile_read_key FROM sync_devices WHERE id=? AND revoked_at IS NULL", (ctx.device_id,)).fetchone()
        if not stored or not stored[0] or stored[0] != encoded:
            raise HTTPException(428, "profile key enrollment required")
        return _key(stored[0])

    @app.post("/v1/profile-read/challenge")
    async def challenge(request: Request, authorization: str | None = Header(default=None)):
        data = await request.json()
        ctx = authorize(authorization)
        check_key(ctx, data.get("key"))
        cid = data.get("customer_id")
        if not isinstance(cid, str) or not 1 <= len(cid) <= 128:
            raise HTTPException(422, "invalid customer")
        value = secrets.token_bytes(32)
        challenges[ctx.device_id] = (cid, value, time.monotonic() + 60)
        return {"challenge": base64.b64encode(value).decode("ascii")}

    @app.post("/v1/profile-read/reveal")
    async def reveal(request: Request, authorization: str | None = Header(default=None)):
        data = await request.json()
        ctx = authorize(authorization)
        key = check_key(ctx, data.get("key"))
        pending = challenges.pop(ctx.device_id, None)
        if not pending or pending[0] != data.get("customer_id") or pending[2] <= time.monotonic():
            raise HTTPException(403, "request expired")
        try:
            signature = data.get("signature")
            if not isinstance(signature, str) or len(signature) > 140:
                raise ValueError
            key.verify(base64.b64decode(signature, validate=True), pending[1], ec.ECDSA(hashes.SHA256()))
        except (ValueError, InvalidSignature):
            raise HTTPException(403, "verification failed") from None
        customer = repo.get_customer(store.conn, pending[0])
        if customer is None:
            raise HTTPException(410, "customer no longer available")
        store.conn.execute(
            "INSERT INTO audit_log(id,actor,action,entity,entity_id,customer_id,fields,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (repo._new_id(), "mobile:" + ctx.device_id, "mobile_rrn_view", "customer", pending[0], pending[0], '["rrn"]', repo._now()),
        )
        return {"rrn": customer.get("rrn")}
