"""Concrete adapters: open a guarded MCP session for TikTok (OAuth) or vidIQ (API key)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from ..config import get_settings
from .mcp_client import AuthExpired, McpProvider
from .tiktok_oauth import get_access_token


@asynccontextmanager
async def tiktok(job_run_id: int | None = None) -> AsyncIterator[McpProvider]:
    """Opens a TikTok MCP session; on a 401 at open time, force-refresh once and retry."""
    s = get_settings()
    try:
        async with McpProvider("tiktok", s.tiktok_url, get_access_token, job_run_id) as p:
            yield p
            return
    except AuthExpired:
        pass

    async def forced() -> str:
        return await get_access_token(force_refresh=True)

    async with McpProvider("tiktok", s.tiktok_url, forced, job_run_id) as p:
        yield p


@asynccontextmanager
async def vidiq(job_run_id: int | None = None) -> AsyncIterator[McpProvider]:
    s = get_settings()
    if not s.vidiq_api_key:
        raise RuntimeError("VIDIQ_API_KEY is not configured on this service")

    async def key() -> str:
        return s.vidiq_api_key

    async with McpProvider("vidiq", s.vidiq_url, key, job_run_id) as p:
        yield p
