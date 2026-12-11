"""TikTok Social MCP OAuth (verified in Phase 0): RFC 7591 dynamic registration, PKCE S256,
HTTPS callback, public client (no secret), 24 h access token, ~365 d refresh token.

Production hardening vs. the Phase 0 probe:
  * OAuth state stored server-side (hashed), bound to the owner session, 10-minute TTL, one use.
  * Client id + tokens AES-GCM encrypted at rest; key id recorded for rotation.
  * Single-flight refresh via a Postgres advisory lock; re-read after acquiring the lock.
"""
from __future__ import annotations

import asyncio

import base64
import datetime as dt
import hashlib
import secrets
import uuid

import httpx
from sqlalchemy import select, text, update

from ..config import get_settings
from ..crypto import decrypt_json, encrypt_json, sha256_hex
from ..db import session_scope
from ..logging_setup import log
from ..models import AuditEvent, OAuthClient, OAuthState, OAuthToken, ProviderConnection

PROVIDER = "tiktok"
SCOPES = [
    # Read-only request. TikTok's broker granted MORE than this in Phase 0, so the tool
    # allowlist (not scope) is the safety boundary.
    "user.info.basic", "user.info.username", "user.info.stats", "user.info.profile",
    "user.account.type", "user.insights", "video.list", "video.insights", "comment.list",
    "discovery.search.words",
]
STATE_TTL = dt.timedelta(minutes=10)
REFRESH_SKEW = dt.timedelta(minutes=30)
LOCK_KEY = 7_331_001  # advisory lock id for tiktok refresh


class OAuthError(Exception):
    pass


def _as() -> str:
    return get_settings().tiktok_url + "/oauth/tiktok"


def redirect_uri() -> str:
    return get_settings().public_base_url + "/api/oauth/tiktok/callback"


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


async def _register(client: httpx.AsyncClient, ruri: str) -> str:
    r = await client.post(_as() + "/register", json={
        "client_name": "Jay Society Intelligence", "redirect_uris": [ruri],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none", "scope": " ".join(SCOPES)})
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code not in (200, 201) or not j.get("client_id"):
        raise OAuthError(f"client registration failed (HTTP {r.status_code}, {str(j.get('error', ''))[:80]})")
    return j["client_id"]


async def _active_client(ruri: str) -> tuple[uuid.UUID, str]:
    with session_scope() as db:
        row = db.execute(select(OAuthClient).where(OAuthClient.provider == PROVIDER, OAuthClient.active.is_(True),
                                                   OAuthClient.redirect_uri == ruri)).scalars().first()
        if row:
            return row.id, decrypt_json(row.client_enc, "oauth_client:tiktok", row.key_id)["client_id"]
    async with httpx.AsyncClient(timeout=20) as c:
        cid = await _register(c, ruri)
    enc, kid = encrypt_json({"client_id": cid}, "oauth_client:tiktok")
    with session_scope() as db:
        db.execute(update(OAuthClient).where(OAuthClient.provider == PROVIDER).values(active=False))
        row = OAuthClient(provider=PROVIDER, redirect_uri=ruri, client_enc=enc, key_id=kid, active=True)
        db.add(row)
        db.flush()
        db.add(AuditEvent(actor="system", action="oauth.client_registered", target=PROVIDER))
        log("oauth", "registered new TikTok MCP client")
        return row.id, cid


async def begin(session_id: uuid.UUID) -> str:
    """Return the TikTok authorize URL for the owner's browser."""
    ruri = redirect_uri()
    client_row, client_id = await _active_client(ruri)
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    state = _b64url(secrets.token_bytes(32))
    venc, kid = encrypt_json({"v": verifier}, "oauth_state:tiktok")
    with session_scope() as db:
        db.add(OAuthState(state_hash=sha256_hex(state), provider=PROVIDER, session_id=session_id,
                          client_row_id=client_row, verifier_enc=venc, key_id=kid, redirect_uri=ruri,
                          expires_at=_now() + STATE_TTL))
        # garbage-collect expired states
        db.execute(text("DELETE FROM oauth_states WHERE expires_at < now() - interval '1 day'"))
    q = httpx.QueryParams({"response_type": "code", "client_id": client_id, "redirect_uri": ruri,
                           "scope": " ".join(SCOPES), "state": state, "code_challenge": challenge,
                           "code_challenge_method": "S256", "resource": get_settings().tiktok_url})
    return f"{_as()}/authorize?{q}"


def _token_fields(j: dict) -> dict:
    now = _now()
    exp = j.get("expires_in")
    rexp = j.get("refresh_token_expires_in", j.get("refresh_expires_in"))
    return {
        "access_expires_at": now + dt.timedelta(seconds=int(exp)) if isinstance(exp, (int, float)) else None,
        "refresh_expires_at": now + dt.timedelta(seconds=int(rexp)) if isinstance(rexp, (int, float)) else None,
        "scope": j.get("scope"),
    }


async def _token_request(params: dict) -> dict:
    params = {**params, "resource": get_settings().tiktok_url}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(_as() + "/token", data=params)
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code != 200 or not j.get("access_token") or j.get("error"):
        raise OAuthError(f"token endpoint HTTP {r.status_code} {str(j.get('error', ''))[:60]} "
                         f"{str(j.get('error_description', ''))[:120]}".strip())
    return j


async def complete(session_id: uuid.UUID, state: str, code: str) -> None:
    sh = sha256_hex(state or "")
    with session_scope() as db:
        st = db.execute(select(OAuthState).where(OAuthState.state_hash == sh).with_for_update()).scalar_one_or_none()
        if st is None or st.used_at is not None or st.expires_at < _now():
            raise OAuthError("authorization link expired or already used; start again")
        if st.session_id != session_id:
            raise OAuthError("authorization was started from a different login session")
        st.used_at = _now()
        verifier = decrypt_json(st.verifier_enc, "oauth_state:tiktok", st.key_id)["v"]
        client_row = db.get(OAuthClient, st.client_row_id)
        client_id = decrypt_json(client_row.client_enc, "oauth_client:tiktok", client_row.key_id)["client_id"]
        ruri = st.redirect_uri
        client_row_id = client_row.id
    j = await _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": ruri,
                              "client_id": client_id, "code_verifier": verifier})
    enc, kid = encrypt_json({"access_token": j["access_token"], "refresh_token": j.get("refresh_token")},
                            "oauth_token:tiktok")
    f = _token_fields(j)
    with session_scope() as db:
        tok = db.get(OAuthToken, PROVIDER)
        if tok is None:
            tok = OAuthToken(provider=PROVIDER, client_row_id=client_row_id, ciphertext=enc, key_id=kid,
                             obtained_at=_now(), version=1, **f)
            db.add(tok)
        else:
            tok.client_row_id, tok.ciphertext, tok.key_id = client_row_id, enc, kid
            tok.obtained_at, tok.refreshed_at, tok.refresh_count = _now(), None, 0
            tok.last_refresh_error = None
            tok.version += 1
            for k, v in f.items():
                setattr(tok, k, v)
        conn = db.get(ProviderConnection, PROVIDER) or ProviderConnection(provider=PROVIDER)
        conn.status, conn.last_ok_at, conn.last_error = "connected", _now(), None
        conn.details = {"granted_scope": j.get("scope"), "requested_scope": " ".join(SCOPES)}
        db.merge(conn)
        db.add(AuditEvent(actor="owner", action="oauth.connected", target=PROVIDER,
                          details={"granted_scope": j.get("scope")}))
    log("oauth", "tiktok connected", scope=j.get("scope"))


def token_status() -> dict:
    with session_scope() as db:
        t = db.get(OAuthToken, PROVIDER)
        if t is None:
            return {"connected": False}
        return {"connected": True, "scope": t.scope, "access_expires_at": t.access_expires_at,
                "refresh_expires_at": t.refresh_expires_at, "obtained_at": t.obtained_at,
                "refreshed_at": t.refreshed_at, "refresh_count": t.refresh_count,
                "last_refresh_error": t.last_refresh_error}


async def get_access_token(force_refresh: bool = False) -> str:
    """Return a valid access token, refreshing (single-flight) when near expiry."""
    with session_scope() as db:
        t = db.get(OAuthToken, PROVIDER)
        if t is None:
            raise OAuthError("TikTok is not connected")
        fresh = t.access_expires_at and t.access_expires_at - _now() > REFRESH_SKEW
        if fresh and not force_refresh:
            return decrypt_json(t.ciphertext, "oauth_token:tiktok", t.key_id)["access_token"]
        version_seen = t.version
    return await _refresh(version_seen, force_refresh)


_REFRESH_LOCK: asyncio.Lock | None = None


def _refresh_lock() -> asyncio.Lock:
    global _REFRESH_LOCK
    if _REFRESH_LOCK is None:
        _REFRESH_LOCK = asyncio.Lock()
    return _REFRESH_LOCK


async def _refresh(version_seen: int, force: bool) -> str:
    # In-process single flight first (a blocking DB lock inside the event loop would deadlock),
    # then a Postgres advisory lock to serialize against the other service (web vs cron).
    async with _refresh_lock():
        return await _refresh_locked(version_seen, force)


async def _refresh_locked(version_seen: int, force: bool) -> str:
    try:
        with session_scope() as db:
            # Transaction-scoped advisory lock: serializes against the other service (web vs cron)
            # for the whole read-refresh-write, so a refresh token is never used twice concurrently.
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
            t = db.execute(select(OAuthToken).where(OAuthToken.provider == PROVIDER).with_for_update()).scalar_one()
            tokens = decrypt_json(t.ciphertext, "oauth_token:tiktok", t.key_id)
            if t.version != version_seen and not force:
                return tokens["access_token"]  # someone else refreshed while we waited
            if not tokens.get("refresh_token"):
                raise OAuthError("no refresh token stored; reconnect TikTok")
            client = db.get(OAuthClient, t.client_row_id)
            client_id = decrypt_json(client.client_enc, "oauth_client:tiktok", client.key_id)["client_id"]
            j = await _token_request({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                      "client_id": client_id})
            rotated = bool(j.get("refresh_token")) and j.get("refresh_token") != tokens["refresh_token"]
            new = {"access_token": j["access_token"], "refresh_token": j.get("refresh_token") or tokens["refresh_token"]}
            t.ciphertext, t.key_id = encrypt_json(new, "oauth_token:tiktok")
            for k, v in _token_fields(j).items():
                if v is not None or k == "access_expires_at":
                    setattr(t, k, v)
            t.refreshed_at, t.refresh_count, t.version = _now(), t.refresh_count + 1, t.version + 1
            t.last_refresh_error = None
            log("oauth", "tiktok refreshed", rotated=rotated, refresh_count=t.refresh_count)
            return new["access_token"]
    except OAuthError as e:
        # recorded in its own transaction (the refresh transaction rolled back) so the UI shows it
        with session_scope() as db:
            t = db.get(OAuthToken, PROVIDER)
            if t:
                t.last_refresh_error = str(e)[:300]
            conn = db.get(ProviderConnection, PROVIDER)
            if conn:
                conn.status, conn.last_error, conn.last_error_at = "needs_reconnect", str(e)[:300], _now()
        log("oauth", "tiktok refresh failed", error=str(e)[:200])
        raise


def disconnect() -> None:
    with session_scope() as db:
        t = db.get(OAuthToken, PROVIDER)
        if t:
            db.delete(t)
        conn = db.get(ProviderConnection, PROVIDER)
        if conn:
            conn.status = "disconnected"
        db.add(AuditEvent(actor="owner", action="oauth.disconnected", target=PROVIDER))
