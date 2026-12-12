"""A stand-in for the Anthropic SDK: records requests and answers with canned JSON per task (no network, no spend)."""
import asyncio
import dataclasses
import json
from types import SimpleNamespace as NS


class FakeAnthropic:
    calls: list = []
    responder = staticmethod(lambda req: {})
    usage = {"input_tokens": 3000, "output_tokens": 800, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    delay = 0.0
    stop_reason = "end_turn"

    def __init__(self, **kw):
        self.messages = NS(create=self._create)

    async def _create(self, **req):
        FakeAnthropic.calls.append(req)
        if FakeAnthropic.delay:
            await asyncio.sleep(FakeAnthropic.delay)
        data = FakeAnthropic.responder(req)
        return NS(stop_reason=FakeAnthropic.stop_reason, usage=NS(**FakeAnthropic.usage),
                  content=[NS(type="text", text=json.dumps(data))])


def task_of(req) -> str:
    """The task instructions are the second system block."""
    return req["system"][1]["text"]


def payload_of(req) -> dict:
    return json.loads(req["messages"][0]["content"][-1]["text"])


def install(monkeypatch, responder, **settings):
    import anthropic

    from jsi import ai, seed
    from jsi.db import session_scope
    from jsi.models import Setting
    FakeAnthropic.calls = []
    FakeAnthropic.responder = staticmethod(responder)
    FakeAnthropic.delay = 0.0
    FakeAnthropic.stop_reason = "end_turn"
    FakeAnthropic.usage = {"input_tokens": 3000, "output_tokens": 800, "cache_read_input_tokens": 0,
                           "cache_creation_input_tokens": 0}
    monkeypatch.setattr(anthropic, "AsyncAnthropic", FakeAnthropic)
    s = dataclasses.replace(ai.get_settings(), anthropic_api_key="sk-ant-test-not-a-real-key")
    monkeypatch.setattr(ai, "get_settings", lambda: s)
    with session_scope() as db:
        db.merge(Setting(key="ai_engine", value={**ai.DEFAULTS, "enabled": True, **settings}))
    return FakeAnthropic
