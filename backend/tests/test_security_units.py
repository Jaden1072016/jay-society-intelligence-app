"""Redaction, envelope classification, allowlist, crypto, log hygiene."""
import json
import logging

import pytest

from jsi.crypto import CryptoError, decrypt_json, encrypt_json
from jsi.logging_setup import RedactingFormatter
from jsi.providers.allowlist import TIKTOK_READ, VIDIQ_READ, allowlist_for, looks_like_write
from jsi.providers.envelope import classify_result
from jsi.redact import redact_text, sanitize

SECRETS = ("vq_test_key_ABCDEFGHIJKLMNOP1234",)


# ---------------------------------------------------------------- redaction
def test_bearer_and_known_secret_masked():
    s = redact_text("Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345 key=vq_test_key_ABCDEFGHIJKLMNOP1234", SECRETS)
    assert "abcdefghijklmnopqrstuvwxyz012345" not in s
    assert "vq_test_key_ABCDEFGHIJKLMNOP1234" not in s


def test_scope_list_not_mistaken_for_basic_credential():
    s = redact_text("scope=user.info.basic comment.list video.list")
    assert "comment.list" in s


def test_jwt_masked():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
    assert "dozjgNryP4J3jVmNHl0w5N" not in redact_text(f"token {jwt}")


def test_escaped_cdn_url_params_masked():
    raw = r'"https:\/\/p16.tiktokcdn.com\/img.jpeg?x-expires=1796&x-signature=SIGabc123def456&refresh_token=rtABCDEFGHIJKLMNOP"'
    s = redact_text(raw)
    assert "SIGabc123def456" not in s
    assert "rtABCDEFGHIJKLMNOP" not in s


def test_oauth_code_and_state_in_url_masked():
    s = redact_text("GET /api/oauth/tiktok/callback?code=AUTHCODE1234567890&state=STATEVALUE987654321")
    assert "AUTHCODE1234567890" not in s and "STATEVALUE987654321" not in s


def test_sanitize_drops_pii_keeps_numeric_code():
    out = sanitize({"code": 0, "data": {"comments": [{"text": "fire", "display_name": "Some Person", "username": "someone",
                                                      "user_id": "123"}], "access_token": "act.SECRETSECRETSECRET"}})
    c = out["data"]["comments"][0]
    assert out["code"] == 0
    assert c["text"] == "fire"
    assert "display_name" not in c and "username" not in c and "user_id" not in c
    assert "SECRETSECRETSECRET" not in json.dumps(out)


def test_log_formatter_redacts_whole_line(monkeypatch):
    rec = logging.LogRecord("jsi", logging.INFO, __file__, 1, "token=%s", ("Bearer zzzzzzzzzzzzzzzzzzzzzzzzzzzz",), None)
    line = RedactingFormatter().format(rec)
    assert "zzzzzzzzzzzzzzzzzzzzzzzzzzzz" not in line


# ---------------------------------------------------------------- envelope
def _mcp(text, is_error=False):
    class C:  # mimics mcp TextContent
        type = "text"

        def __init__(self, t):
            self.text = t

    class R:
        isError = is_error
        structuredContent = None
        content = [C(text)]
    return R()


def test_tiktok_ok():
    c = classify_result(_mcp(open("tests/fixtures/tiktok_account.json").read()))
    assert c.status == "ok" and c.request_id == "REQ1"


def test_tiktok_error_code_is_provider_error():
    c = classify_result(_mcp('{"code":40002,"message":"Invalid param: can\'t find relevant videos","request_id":"x"}'))
    assert c.status == "provider_error"


def test_valid_empty_is_not_error():
    c = classify_result(_mcp('{"code":0,"message":"OK","data":{"cursor":0,"has_more":false}}'))
    assert c.status in ("empty", "ok") and c.ok


def test_is_error_flag():
    assert classify_result(_mcp("Unauthorized", is_error=True)).status == "provider_error"


def test_error_phrase_in_plain_text():
    assert classify_result(_mcp("Error: rate limit exceeded")).status == "provider_error"


def test_vidiq_credits_extracted():
    c = classify_result(_mcp('{"videos":[{"id":"1"}],"_credits":{"used":5}}'))
    assert c.ok and c.credits_used == 5


# ---------------------------------------------------------------- allowlist
@pytest.mark.parametrize("tool", ["account_user_post_publish", "account_user_photo_publish", "account_user_comment_create",
                                  "account_user_comment_delete", "account_user_comment_reply_create",
                                  "account_user_post_authorize_update", "account_user_mention_hashtag_add"])
def test_tiktok_writes_not_allowlisted(tool):
    assert tool not in TIKTOK_READ
    assert looks_like_write(tool)


@pytest.mark.parametrize("tool", ["vidiq_social_post_publish", "vidiq_instagram_publish_reel", "vidiq_reply_to_comment",
                                  "vidiq_update_video", "vidiq_video_upload", "vidiq_social_post_draft_create"])
def test_vidiq_writes_not_allowlisted(tool):
    assert tool not in VIDIQ_READ


def test_allowlisted_tools_are_not_writes():
    for t in allowlist_for("tiktok") | allowlist_for("vidiq"):
        assert not looks_like_write(t), t


def test_unknown_provider_has_empty_allowlist():
    assert not allowlist_for("buffer")


async def test_refused_call_never_reaches_network():
    from sqlalchemy import select

    from jsi.db import session_scope
    from jsi.models import ProviderCall
    from jsi.providers.mcp_client import McpProvider, ToolRefused

    async def tok():
        return "x"
    p = McpProvider("tiktok", "https://invalid.invalid/mcp", tok)  # never opened
    with pytest.raises(ToolRefused):
        await p.call("account_user_post_publish", {"video_url": "https://x"})
    with session_scope() as db:
        row = db.scalars(select(ProviderCall)).one()
        assert row.status == "refused" and row.tool == "account_user_post_publish"


# ---------------------------------------------------------------- crypto
def test_crypto_roundtrip_unique_nonce():
    a, kid = encrypt_json({"t": "secret"}, "oauth_token:tiktok")
    b, _ = encrypt_json({"t": "secret"}, "oauth_token:tiktok")
    assert a != b
    assert decrypt_json(a, "oauth_token:tiktok", kid) == {"t": "secret"}


def test_crypto_purpose_bound():
    a, kid = encrypt_json({"t": "secret"}, "oauth_token:tiktok")
    with pytest.raises(CryptoError):
        decrypt_json(a, "oauth_state:tiktok", kid)


def test_crypto_tamper_detected():
    a, kid = encrypt_json({"t": "secret"}, "p")
    bad = a[:-4] + ("AAAA" if a[-4:] != "AAAA" else "BBBB")
    with pytest.raises(CryptoError):
        decrypt_json(bad, "p", kid)


async def test_paid_call_reads_tool_list_for_cost_before_spending():
    """Production regression: a session that never listed tools priced every paid tool at 10000."""
    from types import SimpleNamespace

    from mcp.types import CallToolResult, TextContent

    from jsi.db import session_scope
    from jsi.providers.mcp_client import McpProvider

    class Sess:
        listed = 0

        async def list_tools(self, cursor=None):
            Sess.listed += 1
            return SimpleNamespace(nextCursor=None, tools=[SimpleNamespace(
                name="vidiq_tiktok_profile", description="Profile.\n\nCost: 5 credit(s) per call.", inputSchema={})])

        async def call_tool(self, tool, args):
            return CallToolResult(content=[TextContent(type="text", text="# @someone\nFollowers: 10")], isError=False)

    async def tok():
        return "x"
    p = McpProvider("vidiq", "https://invalid.invalid/mcp", tok)
    p.session = Sess()
    out = await p.call("vidiq_tiktok_profile", {"handle": "someone"})
    assert out.result.ok and Sess.listed == 1
    await p.call("vidiq_tiktok_profile", {"handle": "someone"})
    assert Sess.listed == 1  # listed once per session
    with session_scope() as db:
        from jsi import budget
        assert budget.summary(db, "vidiq")["used_today"] == 10
