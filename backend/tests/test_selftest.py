"""The production self-test drives the real Studio API end to end (footage source stubbed: no internet in CI)."""
import subprocess

import pytest

from jsi import selftest
from jsi.db import session_scope
from jsi.models import ContentPackage, OwnerSession
from jsi.studio import media
from sqlalchemy import select


@pytest.mark.skipif(not media.available(), reason="ffmpeg not installed")
async def test_selftest_runs_the_whole_studio_flow(monkeypatch, tmp_path):
    src = tmp_path / "talk.webm"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=size=640x360:rate=25:duration=24", "-f", "lavfi", "-i",
                    "sine=frequency=220:duration=24", "-c:v", "libvpx", "-b:v", "300k", "-c:a", "libopus",
                    "-shortest", str(src)], check=True)

    async def fake_find(_client):
        return [{"title": "File:test.webm", "url": "https://example.test/test.webm", "page": "p", "license": "CC0", "size": 1}]

    async def fake_dl(_client, _url):
        return src.read_bytes()

    monkeypatch.setattr(selftest, "find_clip", fake_find)
    monkeypatch.setattr(selftest, "_download", fake_dl)
    real_sleep = selftest.asyncio.sleep
    monkeypatch.setattr(selftest.asyncio, "sleep", lambda s: real_sleep(0))
    from jsi.studio import packages as P
    # the scheduled time is ~75 s ahead; make dispatch see it as due
    real_dispatch = P.dispatch_due
    monkeypatch.setattr(P, "dispatch_due", lambda db, at=None: real_dispatch(db, selftest.dt.datetime.now(selftest.UTC)
                                                                               + selftest.dt.timedelta(minutes=5)))
    rep = await selftest.run()
    assert rep["ok"], rep["steps"]
    assert rep["steps"]["render"]["size"] == "1080x1920"
    assert rep["steps"]["approval_gate"]["wrong_hash_refused"]
    assert rep["steps"]["time_to_post"]["state"] == "needs_manual_finish"
    assert {f["kind"] for f in rep["files"]} == {"upload", "render"}
    with session_scope() as db:
        assert db.get(ContentPackage, rep["package_id"]).state == "archived"
        assert all(s.revoked_at for s in db.scalars(select(OwnerSession)))
    # next boot: the files are still there
    assert selftest._check_previous()["all_kept"] is True
