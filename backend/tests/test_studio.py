"""Phase 4-7: media engine, clip score, approval state machine, humanizer, lab, studio API."""
import datetime as dt
import subprocess
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from jsi import lab
from jsi.api.app import app
from jsi.db import session_scope
from jsi.models import ContentPackage, Experiment, MediaAsset, OwnVideo, OwnVideoSnapshot, Setting
from jsi.studio import humanizer, media, packages as P
from tests.test_api import login

UTC = dt.timezone.utc
needs_ffmpeg = pytest.mark.skipif(not media.available(), reason="ffmpeg not installed")


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    if not media.available():
        pytest.skip("ffmpeg not installed")
    out = tmp_path_factory.mktemp("m") / "sample.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=size=640x360:rate=30:duration=24", "-f", "lavfi", "-i", "sine=frequency=440:duration=24",
                    "-filter_complex", "[1:a]volume='if(between(t,6,8)+between(t,15,16.5),0,if(between(t,10,13),3,0.4))':eval=frame[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "35", "-c:a", "aac",
                    "-b:a", "48k", "-shortest", str(out)], check=True)
    return out


@needs_ffmpeg
def test_probe_analyze_and_clip_score(sample):
    info = media.probe(sample)
    assert 23 < info["duration"] < 25 and info["width"] == 640 and info["has_audio"]
    an = media.analyze(sample, info)
    assert len(an["silences"]) >= 2 and len(an["loudness"]) >= 40
    # the timeline must actually be measured (FFmpeg 6 needs -loglevel verbose; a flat -70 line hid the hype moment)
    assert max(an["loudness"]) - min(an["loudness"]) > 10 and an["integrated_lufs_est"] is not None
    assert any(5.5 <= s <= 6.6 for s, _e in an["silences"])
    clips = media.score_clips(an, info["duration"], "talking", None)
    assert clips and all(0 <= c["score"] <= 100 for c in clips)
    c = clips[0]
    assert set(c["components"]) == set(media.WEIGHTS)
    assert c["components"]["similarity"]["label"] == "missing"  # no comparables yet
    assert abs(sum(media.WEIGHTS.values()) - 1) < 1e-9
    # the loud section 10-13 s should be inside the best clip
    assert c["start_s"] <= 10 and c["end_s"] >= 13
    for a in clips:
        for b in clips:
            if a is not b:
                assert media._overlap(a, b) < 0.3
    advice = {t["key"] for t in media.enhancement_advice(info, an, "talking")}
    assert "reframe" in advice and "sharpen" in advice  # 640x360 landscape


@needs_ffmpeg
def test_render_vertical_with_jumpcut(sample, tmp_path):
    info = media.probe(sample)
    an = media.analyze(sample, info)
    segs = media.silence_cut_segments(4, 18, an["silences"])
    assert len(segs) >= 2 and sum(b - a for a, b in segs) < 14
    out = tmp_path / "r.mp4"
    r = media.render(sample, out, {"segments": segs, "enhance": ["loudnorm", "sharpen"], "frame": "fit"}, info)
    assert r["width"] == 1080 and r["height"] == 1920 and r["duration"] < 14


def test_clip_score_dance_not_penalized_for_no_speech():
    an = {"loudness": [-20.0] * 60, "silences": [], "cuts": [1.0, 3.0, 5.0, 9.0]}
    c = media.score_clips(an, 30, "dance", None)[0]
    assert c["components"]["coherence"]["value"] == 0.7  # neutral, not 0


def test_similarity_uses_comparables():
    an = {"loudness": [-20.0] * 120, "silences": [], "cuts": [x * 2.0 for x in range(30)]}
    prof = media.comparable_profile([{"duration_s": 15, "pacing": "Fast"}, {"duration_s": 17, "pacing": "Moderate"}])
    c = media.score_clips(an, 60, "reactions", prof)[0]
    assert c["components"]["similarity"]["value"] is not None


def _pkg(db, **kw):
    a = MediaAsset(kind="upload", filename="v.mp4", content_type="video/mp4", size_bytes=1, sha256="a" * 64,
                   storage_key="x.mp4", expires_at=dt.datetime.now(UTC) + dt.timedelta(days=30))
    db.add(a)
    db.flush()
    p = ContentPackage(title="t", source_asset_id=a.id, caption="hello", hashtags=[{"tag": "#jaysociety"}],
                       scheduled_for=dt.datetime.now(UTC) + dt.timedelta(hours=2), state="researched", history=[], **kw)
    db.add(p)
    db.flush()
    return p


def test_approval_binds_to_exact_package_and_edits_void_it():
    with session_scope() as db:
        p = _pkg(db)
        P.request_approval(db, p)
        h = P.compute_hash(db, p)
        with pytest.raises(P.TransitionError):
            P.approve(db, p, "0" * 64)
        P.approve(db, p, h)
        assert p.state == "approved"
        P.queue(db, p)
        p.caption = "hello!!"  # any edit after approval
        P.on_edit(db, p)
        assert p.state == "awaiting_approval" and p.approved_hash is None
        with pytest.raises(P.TransitionError):
            P.queue(db, p)


def test_dispatch_is_manual_only_and_never_calls_provider():
    with session_scope() as db:
        p = _pkg(db)
        P.request_approval(db, p)
        P.approve(db, p, P.compute_hash(db, p))
        P.queue(db, p)
        assert P.dispatch_due(db, dt.datetime.now(UTC)) == []  # not due yet
        moved = P.dispatch_due(db, dt.datetime.now(UTC) + dt.timedelta(hours=3))
        assert moved == [p.id] and p.state == "needs_manual_finish" and p.dispatch["mode"] == "manual"
        assert [h["to"] for h in p.history][-3:] == ["queued", "dispatching", "needs_manual_finish"]
        p2 = _pkg(db, action="direct_post")
        P.request_approval(db, p2)
        with pytest.raises(P.TransitionError):
            P.approve(db, p2, P.compute_hash(db, p2))


def test_reconcile_matches_posted_video():
    with session_scope() as db:
        p = _pkg(db)
        p.caption = "when the omegle guy says this #fyp"
        P.request_approval(db, p)
        P.approve(db, p, P.compute_hash(db, p))
        P.queue(db, p)
        P.dispatch_due(db, dt.datetime.now(UTC) + dt.timedelta(hours=3))
        db.add(OwnVideo(item_id="999", create_time=dt.datetime.now(UTC) + dt.timedelta(hours=2, minutes=5),
                        caption="When the omegle guy says this 😭 #fyp #jaysociety",
                        first_seen_at=dt.datetime.now(UTC), last_seen_at=dt.datetime.now(UTC)))
        db.flush()
        assert P.reconcile_published(db) == [p.id]
        assert p.state == "confirmed_published" and p.published_item_id == "999"


def test_illegal_transitions_refused():
    with session_scope() as db:
        p = _pkg(db)
        for bad in ("approved", "queued", "dispatching", "confirmed_published"):
            with pytest.raises(P.TransitionError):
                P.move(p, bad)


def test_humanizer_keeps_sentences_readable():
    r = humanizer.rules("Get ready to dive into the most INSANE GTA moment — this is a game-changer!!! #gta")
    assert r["text"] == "the most INSANE GTA moment, this is wild! #gta"
    assert humanizer.rules("A testament to my journey, truly next-level")["text"] == "proof of my run, truly crazy"


@needs_ffmpeg
def test_quiet_recording_is_not_one_long_pause(tmp_path):
    out = tmp_path / "quiet.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=size=320x568:rate=30:duration=20",
                    "-f", "lavfi", "-i", "sine=frequency=220:duration=20", "-filter_complex",
                    "[1:a]volume='if(between(t,8,10),0,0.03)':eval=frame[a]", "-map", "0:v", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(out)], check=True)
    an = media.analyze(out)
    assert an["integrated_lufs_est"] < -30 and an["silence_threshold_db"] < -35
    assert an["silence_share"] < 0.3 and any(7.5 <= s <= 8.6 for s, _e in an["silences"])
    assert "loudnorm" in {t["key"] for t in media.enhancement_advice(media.probe(out), an, "talking")}


def test_humanizer_rules():
    r = humanizer.rules("Unleash the chaos — dive into this game-changer!!! 🔥🔥🔥🔥🔥 #gta #gta #fyp")
    assert "unleash" not in r["text"].lower() and "game-changer" not in r["text"].lower() and "—" not in r["text"]
    assert r["text"].count("🔥") <= 2 and r["text"].endswith("#gta #fyp") and r["changes"]
    assert humanizer.rules("just a normal caption")["changes"] == []


async def test_humanizer_ai_unavailable_without_key():
    r = await humanizer.ai_rewrite("hello")
    assert r["available"] is False


def _videos(db, n=21):
    base = dt.datetime(2026, 10, 1, tzinfo=UTC)
    for i in range(n):
        hour_et = (13, 16, 19)[i % 3]
        t = (base + dt.timedelta(days=i)).replace(hour=hour_et + 4)  # ET = UTC-4 in October
        db.add(OwnVideo(item_id=str(100 + i), create_time=t, caption=f"clip {i}", video_duration=15 if i % 3 else 40,
                        first_seen_at=t, last_seen_at=t))
        db.flush()
        views = 3000 if hour_et == 13 else (1000 if hour_et == 16 else 1400) + 10 * i
        db.add(OwnVideoSnapshot(item_id=str(100 + i), observed_at=t + dt.timedelta(days=3), confirmed_until=t,
                                metrics_hash=str(i), video_views=views, full_video_watched_rate=0.3, zero_filled=False,
                                impression_sources=[{"key": "For You", "pct": 0.8 if views > 2000 else 0.5},
                                                    {"key": "Search", "pct": 0.1}]))
    db.flush()


def test_lab_slot_experiment_finds_winner():
    with session_scope() as db:
        _videos(db)
        lab.run_all(db)
        e = db.scalar(select(Experiment).where(Experiment.key == "slot_1pm_4pm_7pm"))
        arms = {a["key"]: a for a in e.result["arms"]}
        assert all(arms[k]["n"] >= 5 for k in ("1pm", "4pm", "7pm"))
        assert e.result.get("winner") == "1pm"
        assert all(ci[0] > 0 for ci in e.result["diff_ci90"].values())
        att = lab.attribution(db)
        fy = next(s for s in att["sources"] if s["source"] == "For You")
        assert fy["corr_with_views_index"] > 0.3
        pm = lab.postmortem(db, "113")
        assert pm and pm["lines"]


def test_lab_collecting_when_too_few():
    with session_scope() as db:
        db.add(Experiment(key="slot_4pm_vs_7pm", title="old", hypothesis="old", variable="post_hour_et", arms=[],
                          metric="views_index", min_per_arm=5, status="running", source="system"))
        _videos(db, 6)
        lab.run_all(db)
        old = db.scalar(select(Experiment).where(Experiment.key == "slot_4pm_vs_7pm"))
        assert old.status == "archived" and "1 PM" in old.result["retired"]  # the stale 4 vs 7 PM test is retired
        e = db.scalar(select(Experiment).where(Experiment.key == "slot_1pm_4pm_7pm"))
        assert e.result["verdict"].startswith("Collecting")


@pytest.fixture
def client():
    return TestClient(app, base_url="https://jsi.example.test")


@pytest.mark.parametrize("path", ["/api/credits/plan", "/api/health/data", "/api/breakouts", "/api/inspiration",
                                  "/api/studio/status", "/api/studio/packages", "/api/lab", "/api/studio/assets/1/file"])
def test_new_routes_require_login(client, path):
    assert client.get(path).status_code == 401


def test_paid_actions_need_confirmation(client):
    csrf = login(client)
    h = {"x-csrf-token": csrf}
    r = client.post("/api/inspiration", json={"url": "https://www.tiktok.com/@a/video/123"}, headers=h)
    assert r.status_code == 400 and "10 vidIQ credits" in r.json()["detail"]
    assert client.post("/api/inspiration", json={"url": "https://evil.test/x", "confirm": True}, headers=h).status_code == 422
    r = client.post("/api/breakouts/search", json={"query": "gta rp funny", "confirm": True}, headers=h)
    assert r.status_code == 409  # no balance recorded -> nothing affordable


@needs_ffmpeg
def test_upload_review_approve_flow(client, sample):
    csrf = login(client)
    h = {"x-csrf-token": csrf}
    data = sample.read_bytes()
    assert client.put("/api/studio/uploads?filename=x.exe", content=b"MZ", headers={**h, "content-type": "application/x-msdownload"}).status_code == 415
    r = client.put("/api/studio/uploads?filename=my%20clip.mp4&category=gta", content=data, headers={**h, "content-type": "video/mp4"})
    assert r.status_code == 200, r.text
    pid, aid = r.json()["package_id"], r.json()["asset"]["id"]
    f = client.get(f"/api/studio/assets/{aid}/file")
    assert f.status_code == 200 and f.content == data
    # processing is off by default (owner approval)
    assert client.post(f"/api/studio/assets/{aid}/analyze", headers=h).status_code == 409
    assert client.put("/api/settings/media_processing_enabled", json=True, headers=h).status_code == 200
    assert client.post(f"/api/studio/assets/{aid}/analyze", headers=h).status_code == 200
    for _ in range(60):
        if client.get(f"/api/studio/assets/{aid}").json()["clips"]:
            break
        time.sleep(0.5)
    asset = client.get(f"/api/studio/assets/{aid}").json()
    assert asset["clips"] and asset["analysis"]["advice"]
    client.patch(f"/api/studio/packages/{pid}", json={"caption": "gta moment"}, headers=h)
    assert client.post(f"/api/studio/packages/{pid}/request-approval", headers=h).json()["state"] == "awaiting_approval"
    rev = client.get(f"/api/studio/packages/{pid}/review").json()
    assert "will not post for you" in rev["action_text"]
    assert client.post(f"/api/studio/packages/{pid}/approve", json={"package_hash": "f" * 64}, headers=h).status_code == 409
    ok = client.post(f"/api/studio/packages/{pid}/approve", json={"package_hash": rev["package_hash"]}, headers=h)
    assert ok.status_code == 200 and ok.json()["approved"] is True
    # edit after approval voids it
    j = client.patch(f"/api/studio/packages/{pid}", json={"caption": "gta moment 2"}, headers=h).json()
    assert j["state"] == "awaiting_approval" and j["approved"] is False
    bad = client.patch(f"/api/studio/packages/{pid}", json={"hashtags": ["#ok", "bad tag!"]}, headers=h)
    assert bad.status_code == 422


def test_retention_keeps_originals_and_approved_exports_and_cleans_the_rest(tmp_path):
    import os
    from jsi.studio import retention, storage
    old = dt.datetime.now(UTC) - dt.timedelta(days=10)
    keys = {}
    for name in ("orig", "approved_render", "superseded_render", "current_draft_render"):
        k = storage.new_key(".mp4")
        storage.path_for(k).write_bytes(b"x" * 100)
        keys[name] = k
    part = storage.root() / "abandoned.mp4.part"
    part.write_bytes(b"y")
    os.utime(part, (0, 0))
    scratch = storage.tmp_dir() / "half.mp4"
    scratch.write_bytes(b"z")
    os.utime(scratch, (0, 0))
    with session_scope() as db:
        assets = {}
        for name, k in keys.items():
            a = MediaAsset(kind="upload" if name == "orig" else "render", filename=name, content_type="video/mp4",
                           size_bytes=100, sha256="0" * 64, storage_key=k, status="stored", created_at=old,
                           retention="keep" if name == "orig" else "auto")
            db.add(a)
            db.flush()
            assets[name] = a
        db.add(ContentPackage(title="a", state="approved", render_asset_id=assets["approved_render"].id,
                              source_asset_id=assets["orig"].id, history=[]))
        db.add(ContentPackage(title="b", state="edited", render_asset_id=assets["current_draft_render"].id, history=[]))
        db.flush()
        r = retention.maintain(db)
        assert r["superseded_renders"] == 1 and r["temp_files"] == 2
        assert storage.path_for(keys["orig"]).exists() and assets["orig"].retention == "keep"
        assert storage.path_for(keys["approved_render"]).exists() and assets["approved_render"].retention == "keep"
        assert storage.path_for(keys["current_draft_render"]).exists()
        assert not storage.path_for(keys["superseded_render"]).exists() and assets["superseded_render"].status == "deleted"
    cap = storage.capacity()
    assert cap["level"] in ("ok", "warn", "full") and cap["capacity_bytes"] > 0


def test_storage_warns_and_blocks_near_capacity(monkeypatch):
    from jsi.studio import storage
    monkeypatch.setattr(storage, "usage_bytes", lambda: int(4.2 * 1024 ** 3))
    import dataclasses
    s = dataclasses.replace(storage.get_settings(), storage_capacity_mb=5000)
    monkeypatch.setattr(storage, "get_settings", lambda: s)
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda p: type("D", (), {"free": 100 * 1024 ** 3})())
    c = storage.capacity()
    assert c["level"] == "warn" and "never deleted" in c["message"]
    assert storage.can_store(10 * 1024 ** 2) and not storage.can_store(600 * 1024 ** 2)
