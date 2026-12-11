"""Guarded MCP client used by every provider adapter."""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import re
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from .. import budget
from ..config import get_settings
from ..db import session_scope
from ..logging_setup import log
from ..models import ProviderCall, ProviderConnection, RawPayload, ToolCatalog
from ..redact import redact_text, sanitize
from .allowlist import VIDIQ_FREE, allowlist_for, looks_like_write
from .envelope import Classified, classify_result

COST_RX = re.compile(r"Cost:\s*(\d+)\s*credit", re.I)
TRANSIENT = ("timeout", "temporarily", "502", "503", "504", "429", "connection", "reset", "eof")


class ToolRefused(Exception):
    pass


class AuthExpired(Exception):
    pass


@dataclass
class CallOutcome:
    call_id: int | None
    result: Classified
    tool: str


class _Breaker:
    def __init__(self) -> None:
        self.failures: dict[str, int] = {}
        self.open_until: dict[str, float] = {}

    def check(self, provider: str) -> None:
        if self.open_until.get(provider, 0) > time.monotonic():
            raise ToolRefused(f"{provider} circuit open after repeated failures; retry later")

    def record(self, provider: str, ok: bool) -> None:
        if ok:
            self.failures[provider] = 0
            return
        n = self.failures.get(provider, 0) + 1
        self.failures[provider] = n
        if n >= 5:
            self.open_until[provider] = time.monotonic() + 300


BREAKER = _Breaker()


def parse_cost(description: str | None) -> int | None:
    m = COST_RX.search(description or "")
    return int(m.group(1)) if m else None


class McpProvider:
    """Async context manager: one initialized MCP session for a batch of calls."""

    def __init__(self, provider: str, url: str, token_getter: Callable[[], Awaitable[str]],
                 job_run_id: int | None = None, timeout_s: float = 45.0) -> None:
        self.provider = provider
        self.url = url
        self.token_getter = token_getter
        self.job_run_id = job_run_id
        self.timeout_s = timeout_s
        self.session: ClientSession | None = None
        self.server_info: Any = None
        self._stack: AsyncExitStack | None = None
        self._tools: dict[str, Any] = {}
        self._discovered = False
        self.secrets = get_settings().secret_values

    async def __aenter__(self) -> "McpProvider":
        await self._open()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self._close()

    async def _open(self) -> None:
        token = await self.token_getter()
        self.secrets = tuple(set(self.secrets) | {token})
        self._stack = AsyncExitStack()
        try:
            r, w, _ = await self._stack.enter_async_context(
                streamablehttp_client(self.url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
            )
            self.session = await self._stack.enter_async_context(ClientSession(r, w))
            init = await asyncio.wait_for(self.session.initialize(), self.timeout_s)
        except BaseException as e:  # noqa: BLE001
            await self._close()
            msg = self._err(e)
            if "401" in msg or "unauthorized" in msg.lower():
                raise AuthExpired(msg) from None
            raise
        self.server_info = init.serverInfo

    async def _close(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except BaseException:  # noqa: BLE001 - closing a broken stream
                pass
        self._stack = None
        self.session = None

    def _err(self, e: BaseException) -> str:
        parts = [repr(x) for x in getattr(e, "exceptions", [e])]
        return redact_text(" | ".join(parts), self.secrets)[:500]

    # ------------------------------------------------------------------ discovery
    async def discover(self) -> list[Any]:
        assert self.session is not None
        tools: list[Any] = []
        cursor = None
        for _ in range(20):  # pagination guard
            res = await asyncio.wait_for(self.session.list_tools(cursor=cursor) if cursor else self.session.list_tools(),
                                         self.timeout_s)
            tools.extend(res.tools)
            cursor = getattr(res, "nextCursor", None)
            if not cursor:
                break
        self._tools = {t.name: t for t in tools}
        allow = allowlist_for(self.provider)
        now = dt.datetime.now(dt.timezone.utc)
        with session_scope() as db:
            seen = set()
            for t in tools:
                seen.add(t.name)
                row = db.get(ToolCatalog, (self.provider, t.name))
                access = "read" if (t.name in allow and not looks_like_write(t.name)) else "blocked"
                cost = parse_cost(t.description)
                if row is None:
                    db.add(ToolCatalog(provider=self.provider, name=t.name, description=(t.description or "")[:4000],
                                       input_schema=t.inputSchema, stated_cost=cost, access=access,
                                       last_seen_at=now, present=True))
                else:
                    row.description = (t.description or "")[:4000]
                    row.input_schema = t.inputSchema
                    row.stated_cost = cost
                    row.access = access
                    row.last_seen_at = now
                    row.present = True
            for row in db.query(ToolCatalog).filter(ToolCatalog.provider == self.provider).all():
                if row.name not in seen:
                    row.present = False
            conn = db.get(ProviderConnection, self.provider) or ProviderConnection(provider=self.provider)
            conn.status = "connected"
            conn.server_name = getattr(self.server_info, "name", None)
            conn.server_version = getattr(self.server_info, "version", None)
            conn.tool_count = len(tools)
            conn.last_ok_at = now
            db.merge(conn)
        return tools

    def cost_of(self, tool: str) -> int:
        if self.provider != "vidiq" or tool in VIDIQ_FREE:
            return 0
        t = self._tools.get(tool)
        c = parse_cost(getattr(t, "description", None)) if t else None
        if c is None:
            with session_scope() as db:
                row = db.get(ToolCatalog, (self.provider, tool))
                c = row.stated_cost if row else None
        # Unknown cost on a paid provider => assume above any per-call cap so it is refused.
        return c if c is not None else 10_000

    # ------------------------------------------------------------------ calls
    async def call(self, tool: str, args: dict | None = None, *, store_payload: bool = True,
                   retries: int = 2) -> CallOutcome:
        args = args or {}
        allow = allowlist_for(self.provider)
        if tool not in allow or looks_like_write(tool):
            cid = self._record(tool, args, "refused", f"{tool} not on {self.provider} read allowlist", 0)
            log("provider", "refused", provider=self.provider, tool=tool, reason="not on read allowlist")
            raise ToolRefused(f"{tool} is not on the {self.provider} read allowlist (call {cid})")
        BREAKER.check(self.provider)
        if self.provider == "vidiq" and tool not in VIDIQ_FREE and tool not in self._tools and not self._discovered:
            # Read the live tool list once per session so the stated credit cost is known before
            # any paid call. A tool whose cost still cannot be read is refused by the budget guard.
            self._discovered = True
            try:
                await self.discover()
            except Exception as e:  # noqa: BLE001
                log("provider", "discovery failed", provider=self.provider, error=type(e).__name__)
        cost = self.cost_of(tool)
        rid = None
        if cost > 0:
            try:
                with session_scope() as db:
                    rid = budget.reserve(db, self.provider, cost, note=tool)
            except budget.BudgetRefused as e:
                self._record(tool, args, "refused", f"budget: {e}", 0)
                log("provider", "refused", provider=self.provider, tool=tool, reason=f"budget: {e}"[:200])
                raise ToolRefused(f"budget refused {tool}: {e}") from None
            retries = 0  # never auto-retry a paid call
        attempt = 0
        while True:
            attempt += 1
            t0 = time.monotonic()
            try:
                assert self.session is not None, "session not open"
                raw = await asyncio.wait_for(self.session.call_tool(tool, args), self.timeout_s)
                c = classify_result(raw)
                status = c.status
                err = None if c.ok else c.reason
            except BaseException as e:  # noqa: BLE001
                if isinstance(e, (KeyboardInterrupt, SystemExit)):
                    raise
                c = Classified("malformed", "transport")
                status, err = "transport_error", self._err(e) if not isinstance(e, asyncio.TimeoutError) else "timeout"
            ms = int((time.monotonic() - t0) * 1000)
            transient = status == "transport_error" or (
                status == "provider_error" and any(k in (err or "").lower() for k in TRANSIENT))
            if transient and attempt <= retries:
                await asyncio.sleep(min(8.0, 1.5 * 2 ** (attempt - 1)))
                if status == "transport_error":
                    await self._close()
                    await self._open()
                continue
            break
        BREAKER.record(self.provider, status in ("ok", "empty") or status == "provider_error")
        actual = 0
        if cost > 0:
            if status in ("ok", "empty"):
                actual = c.credits_used if c.credits_used is not None else cost
            elif status == "transport_error":
                actual = cost  # ambiguous: assume spent until balance reconciliation
            else:
                actual = c.credits_used or 0
        payload_id = self._store_payload(tool, c) if (store_payload and c.ok) else None
        cid = self._record(tool, args, status, err, cost, ms=ms, request_id=c.request_id, credits_used=actual if cost else None,
                           payload_id=payload_id)
        if rid is not None:
            with session_scope() as db:
                budget.settle(db, self.provider, rid, cost, actual, cid)
        log("provider", "call", provider=self.provider, tool=tool, status=status, ms=ms, call_id=cid,
            credits=actual if cost else 0, reason=(err or "")[:200])
        if status in ("provider_error", "transport_error") and err and ("401" in err or "token" in err.lower() and "expired" in err.lower()):
            raise AuthExpired(err)
        return CallOutcome(cid, c, tool)

    def _store_payload(self, tool: str, c: Classified) -> int | None:
        body: Any = c.data if c.data is not None else {"text": c.text[:200_000]}
        clean = sanitize(body, self.secrets)
        digest = hashlib.sha256(json.dumps(clean, sort_keys=True, default=str).encode()).hexdigest()
        days = get_settings().raw_retention_days
        with session_scope() as db:
            row = RawPayload(provider=self.provider, tool=tool, sha256=digest, payload=clean,
                             expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days))
            db.add(row)
            db.flush()
            return row.id

    def _record(self, tool: str, args: dict, status: str, err: str | None, reserved: int, *, ms: int | None = None,
                request_id: str | None = None, credits_used: int | None = None, payload_id: int | None = None) -> int:
        with session_scope() as db:
            row = ProviderCall(provider=self.provider, tool=tool, params=sanitize(args, self.secrets), status=status,
                               error_class=(redact_text(err, self.secrets)[:200] if err else None), duration_ms=ms,
                               provider_request_id=request_id, credits_reserved=reserved, credits_used=credits_used,
                               job_run_id=self.job_run_id, payload_id=payload_id,
                               schema_version=getattr(self.server_info, "version", None))
            db.add(row)
            db.flush()
            return row.id
