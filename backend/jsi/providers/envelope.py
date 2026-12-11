"""Strict classification of MCP tool results.

A call is OK only when: transport succeeded, JSON-RPC carried a result, isError is false, the
body is non-empty, and no provider error marker exists at the top level or one level down
(TikTok wraps errors as {"code": 40002, "message": ...}; some servers return error text).
Valid-empty results (e.g. {"code":0,"data":{"comments":[]}}) are status "empty", not errors.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

_ERR_TEXT = re.compile(
    r"\b(unauthori[sz]ed|forbidden|invalid (access )?token|token (has )?expired|insufficient credits|"
    r"rate limit(ed)?|too many requests|permission denied|access denied|not authorized|quota exceeded)\b",
    re.I,
)
_OK_CODES = {0, 200, "0", "200", "ok", "OK", "success"}


@dataclass
class Classified:
    status: str  # ok|empty|provider_error|malformed
    reason: str = "ok"
    data: Any = None  # parsed JSON body (dict/list) or None
    text: str = ""
    request_id: str | None = None
    credits_used: int | None = None
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "empty")


def _err_in(obj: Any, depth: int = 0) -> str | None:
    if depth > 1 or not isinstance(obj, dict):
        return None
    for k in ("error", "errors", "error_code", "err_msg", "error_message"):
        v = obj.get(k)
        if v in (None, "", [], {}, 0, False):
            continue
        if isinstance(v, dict) and str(v.get("code", "")).lower() in ("ok", "0", ""):
            continue  # TikTok {"error":{"code":"ok"}} success shape
        return f"{k} present"
    code = obj.get("code")
    if code is not None and code not in _OK_CODES:
        if isinstance(code, (int, str)):
            return f"code={code} {str(obj.get('message', ''))[:160]}".strip()
    if obj.get("success") is False or obj.get("ok") is False:
        return "success=false"
    if str(obj.get("status", "")).lower() in ("error", "failed", "failure"):
        return "status=error"
    sc = obj.get("status_code") or obj.get("statusCode")
    if isinstance(sc, int) and sc >= 400:
        return f"status_code={sc}"
    for nested_key in ("result", "response"):
        r = _err_in(obj.get(nested_key), depth + 1)
        if r:
            return r
    return None


def _is_empty(data: Any) -> bool:
    if data in (None, "", [], {}):
        return True
    if isinstance(data, dict):
        inner = data.get("data", data)
        if isinstance(inner, dict):
            payload_keys = [k for k in inner if k not in ("cursor", "has_more", "request_id", "message", "code")]
            if not payload_keys:
                return True
            return all(inner[k] in (None, [], {}, "") for k in payload_keys)
    return False


def classify_result(result: Any) -> Classified:
    """`result` is an mcp CallToolResult (or a dict with the same shape, for fixtures)."""
    if result is None:
        return Classified("malformed", "no result")
    get = (lambda k, d=None: result.get(k, d)) if isinstance(result, dict) else (lambda k, d=None: getattr(result, k, d))
    content = get("content") or []
    texts = []
    for c in content:
        ctype = c.get("type") if isinstance(c, dict) else getattr(c, "type", None)
        if ctype == "text":
            texts.append(c.get("text") if isinstance(c, dict) else c.text)
    text = "\n".join(t for t in texts if t)
    structured = get("structuredContent")
    if get("isError"):
        return Classified("provider_error", "isError=true", text=text)
    data: Any = structured
    if data is None and text:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
    rid = data.get("request_id") if isinstance(data, dict) else None
    credits = None
    if isinstance(data, dict) and isinstance(data.get("_credits"), dict):
        u = data["_credits"].get("used")
        credits = u if isinstance(u, int) else None
    if isinstance(data, (dict, list)):
        e = _err_in(data) if isinstance(data, dict) else None
        if e:
            return Classified("provider_error", e, data=data, text=text, request_id=rid)
        if _is_empty(data):
            return Classified("empty", "valid empty", data=data, text=text, request_id=rid, credits_used=credits)
        return Classified("ok", data=data, text=text, request_id=rid, credits_used=credits)
    # Non-JSON text (vidIQ returns markdown for some tools)
    if not text.strip():
        return Classified("malformed", "empty body")
    head = text[:400]
    if _ERR_TEXT.search(head) and re.search(r"error|denied|invalid|insufficient|exceeded|expired|limit", head, re.I):
        return Classified("provider_error", "error text", text=text)
    return Classified("ok", data=None, text=text)
