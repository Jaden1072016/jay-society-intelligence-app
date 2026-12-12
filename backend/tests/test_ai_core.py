"""AI core guarantees: cached system context, answer cache, token limits, ledger, budget caps under concurrency."""
import asyncio

from sqlalchemy import func, select

from jsi import ai
from jsi.db import session_scope
from jsi.models import AICall
from tests.fake_ai import install

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"], "additionalProperties": False}


async def test_call_uses_cached_brief_and_answer_cache_and_ledger(monkeypatch):
    fake = install(monkeypatch, lambda req: {"x": 1})
    r1 = await ai.call_json(session_scope, "lab", "Read the lab.", {"a": 1}, SCHEMA)
    r2 = await ai.call_json(session_scope, "lab", "Read the lab.", {"a": 1}, SCHEMA)
    assert r1["ok"] and r1["data"] == {"x": 1} and not r1["cached"]
    assert r2["ok"] and r2["cached"] and r2["usd"] == 0.0
    assert len(fake.calls) == 1  # the second identical request never reached the API
    req = fake.calls[0]
    assert req["system"][0]["text"].startswith("CREATOR BRIEF") and req["system"][0]["cache_control"]["type"] == "ephemeral"
    assert req["max_tokens"] == ai.TASKS["lab"][1] and req["output_config"]["effort"] == ai.TASKS["lab"][2]
    with session_scope() as db:
        rows = db.scalars(select(AICall).order_by(AICall.id)).all()
        assert [(r.cached, r.input_tokens) for r in rows] == [(False, 3000), (True, 0)]
        assert abs(rows[0].usd - (3000 * 0.10 + 800 * 0.50) / 1e6) < 1e-9
        sp = ai.spend(db)
        assert sp["month"]["calls"] == 2 and sp["month"]["answers_from_cache"] == 1


async def test_input_over_task_limit_is_refused_without_spend(monkeypatch):
    fake = install(monkeypatch, lambda req: {"x": 1})
    r = await ai.call_json(session_scope, "caption", "Rewrite.", {"text": "word " * 40000}, SCHEMA)
    assert not r["ok"] and "too large" in r["error"] and fake.calls == []


async def test_concurrent_calls_cannot_exceed_the_daily_cap(monkeypatch):
    # daily cap $0.03; each caption call reserves its worst case (~$0.001-0.002) and really costs ~$0.0007
    fake = install(monkeypatch, lambda req: {"x": 1}, daily_usd_cap=0.01, monthly_usd_cap=2.0)
    fake.delay = 0.05
    fake.usage = {"input_tokens": 4000, "output_tokens": 1200, "cache_read_input_tokens": 0,
                  "cache_creation_input_tokens": 0}
    rs = await asyncio.gather(*[ai.call_json(session_scope, "caption", "Rewrite.", {"i": i}, SCHEMA) for i in range(40)])
    ok = [r for r in rs if r["ok"]]
    refused = [r for r in rs if not r["ok"]]
    assert ok and refused and all("budget" in r["error"] for r in refused)
    with session_scope() as db:
        spent = db.scalar(select(func.sum(AICall.usd)))
    assert spent <= 0.01 + 1e-9  # never above the cap (ledger is whole tenths of a cent)


async def test_refusal_and_cutoff_are_errors_not_data(monkeypatch):
    fake = install(monkeypatch, lambda req: {"x": 1})
    fake.stop_reason = "max_tokens"
    r = await ai.call_json(session_scope, "lab", "Read.", {"b": 2}, SCHEMA)
    assert not r["ok"] and "cut off" in r["error"]
