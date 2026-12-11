"""Access control, CSRF, login rate limiting, OAuth state binding, static path safety, headers."""
import datetime as dt
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from jsi.api.app import app
from jsi.crypto import encrypt_json, sha256_hex
from jsi.db import session_scope
from jsi.models import OAuthClient, OAuthState, OwnerSession
from jsi.providers import tiktok_oauth

PW = "correct horse battery staple"


@pytest.fixture
def client():
    return TestClient(app, base_url="https://jsi.example.test")


def login(c):
    r = c.post("/api/auth/login", json={"password": PW})
    assert r.status_code == 200, r.text
    return r.json()["csrf"]


def test_health_is_public(client):
    assert client.get("/api/health").json()["ok"] is True


@pytest.mark.parametrize("path", ["/api/today", "/api/analytics", "/api/connections", "/api/creators", "/api/keywords",
                                  "/api/hashtags", "/api/sounds", "/api/timing", "/api/settings", "/api/jobs",
                                  "/api/auth/session", "/api/comments", "/api/ideas/saved"])
def test_every_data_route_requires_login(client, path):
    assert client.get(path).status_code == 401


def test_wrong_password_then_rate_limit(client):
    for _ in range(5):
        assert client.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": PW}).status_code == 429


def test_login_sets_secure_httponly_cookie(client):
    r = client.post("/api/auth/login", json={"password": PW})
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "secure" in sc and "samesite=lax" in sc
    assert PW not in r.text


def test_csrf_required_for_writes(client):
    csrf = login(client)
    assert client.get("/api/today").status_code == 200
    assert client.post("/api/creators", json={"handle": "someone"}).status_code == 403
    assert client.post("/api/creators", json={"handle": "someone"}, headers={"x-csrf-token": "wrong"}).status_code == 403
    r = client.post("/api/creators", json={"handle": "@SomeOne"}, headers={"x-csrf-token": csrf})
    assert r.status_code == 200 and r.json()["handle"] == "someone"


def test_cross_origin_write_refused(client):
    csrf = login(client)
    r = client.post("/api/creators", json={"handle": "x1"}, headers={"x-csrf-token": csrf, "origin": "https://evil.example"})
    assert r.status_code == 403


def test_logout_revokes_session(client):
    csrf = login(client)
    assert client.post("/api/auth/logout", headers={"x-csrf-token": csrf}).status_code == 200
    with session_scope() as db:
        assert db.scalars(select(OwnerSession)).one().revoked_at is not None


def test_handle_validation(client):
    csrf = login(client)
    for bad in ["a", "has space", "../etc", "x" * 40]:
        assert client.post("/api/creators", json={"handle": bad}, headers={"x-csrf-token": csrf}).status_code == 422
    r = client.post("/api/creators", json={"handle": "https://www.tiktok.com/@kai.cenat?lang=en"}, headers={"x-csrf-token": csrf})
    assert r.json()["handle"] == "kai.cenat"


def test_settings_validation(client):
    csrf = login(client)
    h = {"x-csrf-token": csrf}
    assert client.put("/api/settings/watchlist_creators_per_day", json=1, headers=h).status_code == 404  # retired
    assert client.put("/api/settings/vidiq_plan", json={"reserve_share": 2}, headers=h).status_code == 422
    assert client.put("/api/settings/vidiq_plan", json={"hack": 1}, headers=h).status_code == 422
    assert client.put("/api/settings/vidiq_plan", json={"reserve_share": 0.4}, headers=h).status_code == 200
    assert client.put("/api/settings/activity_hours_tz", json="Mars/Base", headers=h).status_code == 422
    assert client.put("/api/settings/activity_hours_tz", json="UTC", headers=h).status_code == 200
    assert client.put("/api/settings/media_processing_enabled", json="yes", headers=h).status_code == 422
    assert client.put("/api/settings/secret_thing", json=1, headers=h).status_code == 404


def test_budget_caps_bounded(client):
    csrf = login(client)
    r = client.put("/api/budgets/vidiq", json={"monthly_cap": 1000, "daily_cap": 5, "per_call_max": 5}, headers={"x-csrf-token": csrf})
    assert r.status_code == 422


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_static_path_traversal(client, tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>app</html>")
    secret = tmp_path.parent / "outside.txt"
    secret.write_text("TOPSECRET")
    from jsi.api import app as appmod
    monkeypatch.setattr(appmod, "_static_dir", lambda: tmp_path)
    r = client.get("/..%2Foutside.txt")
    assert "TOPSECRET" not in r.text
    assert client.get("/anything/deep").text == "<html>app</html>"


# ---------------------------------------------------------------- OAuth state
def _client_row():
    enc, kid = encrypt_json({"client_id": "test-client"}, "oauth_client:tiktok")
    with session_scope() as db:
        row = OAuthClient(provider="tiktok", redirect_uri=tiktok_oauth.redirect_uri(), client_enc=enc, key_id=kid)
        db.add(row)
        db.flush()
        return row.id


def _session():
    with session_scope() as db:
        s = OwnerSession(token_hash=uuid.uuid4().hex, csrf_hash="x", expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1))
        db.add(s)
        db.flush()
        return s.id


async def test_oauth_begin_builds_pkce_url_without_network():
    _client_row()
    sid = _session()
    url = await tiktok_oauth.begin(sid)
    assert "code_challenge_method=S256" in url and "client_id=test-client" in url
    assert "video.publish" not in url
    with session_scope() as db:
        st = db.scalars(select(OAuthState)).one()
        assert st.session_id == sid and len(st.state_hash) == 64


async def _state_for(sid):
    url = await tiktok_oauth.begin(sid)
    return dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))["state"]


async def test_oauth_state_bound_to_session():
    _client_row()
    state = await _state_for(_session())
    with pytest.raises(tiktok_oauth.OAuthError, match="different login session"):
        await tiktok_oauth.complete(_session(), state, "code123")


async def test_oauth_state_expired_or_unknown():
    _client_row()
    sid = _session()
    state = await _state_for(sid)
    with session_scope() as db:
        db.scalars(select(OAuthState)).one().expires_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)
    with pytest.raises(tiktok_oauth.OAuthError):
        await tiktok_oauth.complete(sid, state, "code123")
    with pytest.raises(tiktok_oauth.OAuthError):
        await tiktok_oauth.complete(sid, "never-issued", "code123")


async def test_oauth_state_single_use(monkeypatch):
    _client_row()
    sid = _session()
    state = await _state_for(sid)

    async def fake_token(params):
        assert params["code_verifier"] and params["grant_type"] == "authorization_code"
        return {"access_token": "act.AAAAAAAAAAAAAAAAAAAAAAAA", "refresh_token": "rft.BBBBBBBBBBBBBBBBBBBBB",
                "expires_in": 86400, "refresh_token_expires_in": 31536000, "scope": "user.info.basic"}
    monkeypatch.setattr(tiktok_oauth, "_token_request", fake_token)
    await tiktok_oauth.complete(sid, state, "code123")
    assert tiktok_oauth.token_status()["connected"]
    with pytest.raises(tiktok_oauth.OAuthError):
        await tiktok_oauth.complete(sid, state, "code123")
    # tokens are encrypted at rest
    from jsi.models import OAuthToken
    with session_scope() as db:
        t = db.get(OAuthToken, "tiktok")
        assert "act.AAAA" not in t.ciphertext and "rft.BBBB" not in t.ciphertext
    assert await tiktok_oauth.get_access_token() == "act.AAAAAAAAAAAAAAAAAAAAAAAA"


async def test_refresh_single_flight(monkeypatch):
    import asyncio
    _client_row()
    sid = _session()
    state = await _state_for(sid)
    calls = []

    async def fake_token(params):
        calls.append(params["grant_type"])
        await asyncio.sleep(0.05)
        return {"access_token": f"act.{len(calls):0>24}", "refresh_token": "rft.BBBBBBBBBBBBBBBBBBBBB",
                "expires_in": 86400 if params["grant_type"] == "refresh_token" else 60,
                "refresh_token_expires_in": 31536000}
    monkeypatch.setattr(tiktok_oauth, "_token_request", fake_token)
    await tiktok_oauth.complete(sid, state, "c")  # access token expires in 60s -> needs refresh
    toks = await asyncio.gather(*[tiktok_oauth.get_access_token() for _ in range(5)])
    assert calls.count("refresh_token") == 1
    assert len(set(toks)) == 1
