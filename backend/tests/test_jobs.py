"""Collector steps against a fake provider using real response shapes: idempotency + budget stop."""
import json

from sqlalchemy import func, select

from jsi import budget, jobs, seed
from jsi.db import session_scope
from jsi.models import AccountDaily, Creator, OwnVideo, OwnVideoSnapshot
from jsi.providers.envelope import classify_result
from jsi.providers.mcp_client import CallOutcome, ToolRefused


class Fake:
    def __init__(self, responses):
        self.responses, self.calls = responses, []

    async def call(self, tool, args=None, **kw):
        self.calls.append((tool, args))
        r = self.responses[tool]
        if callable(r) and not isinstance(r, type):
            r = r(args or {})
        if isinstance(r, str):
            r = _wrap(r)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, dict):
            r = _wrap(json.dumps(r))
        return CallOutcome(None, classify_result(r), tool)


def _wrap(text):
    class C:
        type = "text"

    C.text = text

    class R:
        isError = False
        structuredContent = None
        content = [C()]
    return R()


def load(n):
    return json.load(open(f"tests/fixtures/{n}"))


async def test_account_and_posts_idempotent():
    p = Fake({"account_user_get": load("tiktok_account.json"), "account_user_post_list_get": load("tiktok_posts.json")})
    r1 = await jobs.tt_account(p)
    assert r1["days"] == 2 and p.calls[0][1]["start_date"]  # first run backfills
    await jobs.tt_posts(p)
    r2 = await jobs.tt_posts(p)
    assert r2["new_snapshots"] == 0 and r2["unchanged"] == 2
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(OwnVideo)) == 2
        assert db.scalar(select(func.count()).select_from(OwnVideoSnapshot)) == 2
        assert db.scalar(select(func.count()).select_from(AccountDaily)) == 2
    await jobs.tt_account(p)
    with session_scope() as db:
        assert db.scalar(select(func.count()).select_from(AccountDaily)) == 2  # upsert, no duplicates


async def test_watchlist_stops_cleanly_on_budget_refusal():
    with session_scope() as db:
        seed.run(db)
    p = Fake({"vidiq_tiktok_profile_videos": ToolRefused("budget refused: daily cap")})
    res = await jobs.vq_watchlist(p, 2)
    assert res["collected"] == [] and "budget" in res["stopped"]


async def test_watchlist_verifies_handle_on_success():
    with session_scope() as db:
        seed.run(db)
    body = {"content": [{"type": "text", "text": json.dumps({"videos": [{"id": "1", "views": 5}, {"id": "2", "views": 9}]})}]}

    class R:
        isError = False
        structuredContent = None

        class C:
            type = "text"
            text = json.dumps({"videos": [{"id": "1", "views": 5}, {"id": "2", "views": 9}], "_credits": {"used": 5}})
        content = [C()]
    p = Fake({"vidiq_tiktok_profile_videos": R()})
    res = await jobs.vq_watchlist(p, 1)
    assert res["collected"][0]["videos"] == 2
    with session_scope() as db:
        c = db.scalar(select(Creator).where(Creator.handle == res["collected"][0]["handle"]))
        assert c.verified is True


async def test_balance_recorded():
    class R:
        isError = False
        structuredContent = {"type": "limited", "totalCredits": 120, "renewableCredits": 120,
                             "maxRenewableCredits": 150, "renewableResetsAt": "2027-01-01T00:00:00Z"}
        content = []
    p = Fake({"vidiq_balance": R()})
    assert (await jobs.vq_balance(p))["total"] == 120
    with session_scope() as db:
        assert budget.summary(db, "vidiq")
        assert db.get(budget.Budget, "vidiq").provider_balance == 120


async def test_dropped_session_fails_only_its_step():
    """Production regression: a dropped MCP connection raised CancelledError and killed the whole job."""
    import asyncio
    from contextlib import asynccontextmanager

    from jsi import jobs

    @asynccontextmanager
    async def opener(_run_id):
        yield object()

    async def drops(_p):
        raise asyncio.CancelledError("Cancelled via cancel scope")

    async def works(_p):
        return {"rows": 3}

    run = jobs.Run("daily", "test")
    await jobs.in_sessions(run, opener, [("a", drops), ("b", works)])
    assert run.summary["steps"]["a"]["ok"] is False and "session lost" in run.summary["steps"]["a"]["error"]
    assert run.summary["steps"]["b"] == {"ok": True, "rows": 3}
    await asyncio.sleep(0)  # the task is not left cancelled


async def test_lost_session_is_retried_once_in_a_fresh_session(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager

    from jsi import jobs
    real_sleep = asyncio.sleep
    monkeypatch.setattr(jobs.asyncio, "sleep", lambda *_a: real_sleep(0))
    opened = []

    @asynccontextmanager
    async def opener(_run_id):
        opened.append(1)
        yield len(opened)

    async def flaky(p):
        if p == 1:
            raise asyncio.CancelledError("Cancelled via cancel scope")
        return {"rows": 2}

    run = jobs.Run("daily", "test")
    await jobs.in_sessions(run, opener, [("a", flaky)])
    assert run.summary["steps"]["a"] == {"ok": True, "rows": 2} and len(opened) == 2 and run.failed == 0
