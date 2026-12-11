"""Redaction for logs, stored payloads and API error messages.

Policy (spec section 3): never log credentials, OAuth codes, signed CDN URLs or third-party
personal data. Logs carry counts and IDs. Stored raw payloads are sanitized structurally:
secret keys are masked and third-party personal fields are dropped.
"""
from __future__ import annotations

import json
import re
from typing import Any

SECRET_KEYS = {
    "access_token", "refresh_token", "id_token", "token", "api_key", "apikey", "secret",
    "client_secret", "password", "authorization", "code_verifier", "code", "client_id",
    "x-signature", "signature", "cookie", "set-cookie",
}
# Third-party personal data in TikTok/vidIQ payloads (commenters etc.).
PII_KEYS = {
    "display_name", "username", "user_id", "unique_identifier", "profile_image", "avatar",
    "avatar_url", "open_id", "union_id", "nickname", "email", "phone",
}
_URL_SECRET_PARAMS = (
    "code", "token", "access_token", "refresh_token", "key", "api_key", "state", "x-signature",
    "x-expires", "signature", "sig", "policy", "expires", "dr", "shp", "shcp", "ps", "t", "idc",
)
_RX = [
    (re.compile(r"(?<![.\w])(bearer|basic)\s+[A-Za-z0-9._~+/=-]{16,}", re.I), r"\1 [REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), "[REDACTED_JWT]"),
    (re.compile(r'("(?:' + "|".join(re.escape(k) for k in sorted(SECRET_KEYS)) + r')"\s*:\s*)"[^"]{4,}"', re.I),
     r'\1"[REDACTED]"'),
    (re.compile(r"([?&](?:" + "|".join(re.escape(p) for p in _URL_SECRET_PARAMS) + r")=)[^&\s\"'<>]+", re.I),
     r"\1[REDACTED]"),
    (re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^\s\"']+", re.I), "postgresql://[REDACTED]"),
]
_ESCAPES = [("\\u0026", "&"), ("\\u003d", "="), ("\\u003f", "?"), ("\\/", "/")]


def redact_text(s: str, secrets: tuple[str, ...] | list[str] | set[str] = ()) -> str:
    if not s:
        return s
    for a, b in _ESCAPES:
        s = s.replace(a, b)
    for v in secrets:
        if v and len(v) >= 6:
            s = s.replace(v, "[REDACTED]")
    for rx, rep in _RX:
        s = rx.sub(rep, s)
    return s


def sanitize(obj: Any, secrets: tuple[str, ...] = (), drop_pii: bool = True) -> Any:
    """Structural sanitizer for payloads that will be stored or logged."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in SECRET_KEYS and isinstance(v, (str, int)) and kl != "code":
                out[k] = "[REDACTED]"
            elif kl == "code" and isinstance(v, str) and len(v) > 12:
                out[k] = "[REDACTED]"  # OAuth codes; numeric provider status codes are kept
            elif drop_pii and kl in PII_KEYS:
                continue
            else:
                out[k] = sanitize(v, secrets, drop_pii)
        return out
    if isinstance(obj, list):
        return [sanitize(x, secrets, drop_pii) for x in obj]
    if isinstance(obj, str):
        return redact_text(obj, secrets)
    return obj


def safe_json(obj: Any, secrets: tuple[str, ...] = (), limit: int = 2000) -> str:
    s = json.dumps(sanitize(obj, secrets), ensure_ascii=False, default=str)
    return s[:limit]
