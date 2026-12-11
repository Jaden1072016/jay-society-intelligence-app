"""Owner-only auth: argon2 password, DB-backed random session cookie, CSRF header, login rate limit."""
from __future__ import annotations

import datetime as dt
import hmac
import secrets
import uuid
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .crypto import sha256_hex
from .db import get_db, session_scope
from .models import AuditEvent, LoginAttempt, OwnerSession

COOKIE = "jsi_session"
CSRF_HEADER = "x-csrf-token"
MAX_FAILS_15M = 5
MAX_FAILS_24H = 30
_ph = PasswordHasher()
_DUMMY = _ph.hash("not-the-password-" + secrets.token_hex(8))


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _ip_hash(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    ip = fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")
    return sha256_hex(get_settings().auth_secret + "|ip|" + ip)


def password_hash() -> str | None:
    s = get_settings()
    if s.owner_password_hash:
        return s.owner_password_hash
    if s.owner_password:
        return _cached_hash(s.owner_password)
    return None


_hash_cache: dict[str, str] = {}


def _cached_hash(pw: str) -> str:
    k = sha256_hex(pw)
    if k not in _hash_cache:
        _hash_cache.clear()
        _hash_cache[k] = _ph.hash(pw)
    return _hash_cache[k]


def verify_password(pw: str) -> bool:
    h = password_hash()
    try:
        return _ph.verify(h or _DUMMY, pw) and h is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def rate_limited(db: Session, ip_hash: str) -> bool:
    t = _now()
    f15 = db.scalar(select(func.count()).select_from(LoginAttempt).where(
        LoginAttempt.ip_hash == ip_hash, LoginAttempt.ok.is_(False), LoginAttempt.at > t - dt.timedelta(minutes=15)))
    fall = db.scalar(select(func.count()).select_from(LoginAttempt).where(
        LoginAttempt.ok.is_(False), LoginAttempt.at > t - dt.timedelta(hours=24)))
    return (f15 or 0) >= MAX_FAILS_15M or (fall or 0) >= MAX_FAILS_24H


def login(db: Session, request: Request, response: Response, pw: str) -> dict:
    s = get_settings()
    if not password_hash() or not s.auth_secret:
        raise HTTPException(503, "Owner login is not configured on the server yet")
    iph = _ip_hash(request)
    if rate_limited(db, iph):
        raise HTTPException(429, "Too many attempts. Try again later.")
    ok = verify_password(pw or "")
    if not ok:
        # recorded in its own transaction: the request transaction is rolled back by the 401
        with session_scope() as rec:
            rec.add(LoginAttempt(ip_hash=iph, ok=False))
            rec.add(AuditEvent(actor="anon", action="login_failed", target=None, details=None))
        raise HTTPException(401, "Wrong password")
    db.add(LoginAttempt(ip_hash=iph, ok=True))
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    sess = OwnerSession(token_hash=sha256_hex(token), csrf_hash=sha256_hex(csrf),
                        expires_at=_now() + dt.timedelta(days=s.session_days), last_seen_at=_now())
    db.add(sess)
    db.add(AuditEvent(actor="owner", action="login", target=None, details=None))
    db.execute(delete(LoginAttempt).where(LoginAttempt.at < _now() - dt.timedelta(days=7)))
    db.flush()
    _set_cookie(response, token, s.session_days)
    return {"csrf": csrf, "expires_at": sess.expires_at.isoformat()}


def _set_cookie(response: Response, token: str, days: int) -> None:
    s = get_settings()
    response.set_cookie(COOKIE, token, max_age=days * 86400, httponly=True, secure=s.public_base_url.startswith("https"),
                        samesite="lax", path="/")


def logout(db: Session, response: Response, sess: "Owner") -> None:
    row = db.get(OwnerSession, sess.session_id)
    if row:
        row.revoked_at = _now()
    db.add(AuditEvent(actor="owner", action="logout", target=None, details=None))
    response.delete_cookie(COOKIE, path="/")


@dataclass
class Owner:
    session_id: uuid.UUID


def _session_from(db: Session, request: Request) -> OwnerSession | None:
    token = request.cookies.get(COOKIE)
    if not token or len(token) > 200:
        return None
    row = db.scalar(select(OwnerSession).where(OwnerSession.token_hash == sha256_hex(token)))
    if row is None or row.revoked_at is not None or row.expires_at <= _now():
        return None
    return row


def require_owner(request: Request, db: Session = Depends(get_db)) -> Owner:
    row = _session_from(db, request)
    if row is None:
        raise HTTPException(401, "Login required")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not hmac.compare_digest(sha256_hex(sent), row.csrf_hash):
            raise HTTPException(403, "CSRF check failed")
        origin = request.headers.get("origin")
        base = get_settings().public_base_url
        if origin and origin.rstrip("/") != base and not origin.startswith("http://localhost"):
            raise HTTPException(403, "Cross-origin request refused")
    if row.last_seen_at is None or _now() - row.last_seen_at > dt.timedelta(minutes=10):
        row.last_seen_at = _now()
    return Owner(row.id)


def new_csrf(db: Session, owner: Owner) -> str:
    """Rotate CSRF token (e.g. after a page reload, the SPA asks for a fresh one)."""
    csrf = secrets.token_urlsafe(24)
    row = db.get(OwnerSession, owner.session_id)
    row.csrf_hash = sha256_hex(csrf)
    return csrf
