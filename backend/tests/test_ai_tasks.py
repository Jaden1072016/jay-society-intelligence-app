"""Hybrid AI tasks end to end with a fake model: the AI interprets, the math decides and validates."""
import datetime as dt
import json
import subprocess

import pytest
from sqlalchemy import select

from jsi import ai_tasks, classify, radar, seed
from jsi.db import session_scope
from jsi.models import (AIInsight, BreakoutPost, ContentPackage, Experiment, IdeaFeedback, InspirationAnalysis,
                        MediaAsset, RadarIdea, Setting)
from jsi.studio import media, storage
from tests.fake_ai import install, payload_of, task_of

UTC = dt.timezone.utc
FIX = "tests/fixtures/prod_breakouts_2026-12-12.json"
FIX_NOW = dt.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


def _load_research():
    now = dt.datetime.now(UTC)
    shift = now - FIX_NOW
    with session_scope() as db:
        seed.run(db)
        for r in json.load(open(FIX)):
            posted = dt.datetime.fromisoformat(r["posted"]) + shift if r["posted"] else None
            db.add(BreakoutPost(video_id=r["video_id"], query_key=r["search"], source="topic", handle=r["handle"],
                                url=r["url"], caption=r["caption"], views=r["views"], outlier_score=r["outlier"],
                                creator_median=r["median"], followers=r["followers"], duration_s=r["duration_s"],
                                posted_at=posted, analysis=r["analysis"], first_seen_at=now, observed_at=now))


def responder(req):
    task, p = task_of(req), payload_of(req)
    if task.startswith("You label short-form"):
        return {"videos": [{"id": v["id"], "type": "original_personality" if (v.get("followers") or 0) < 100000
                            else "repost_influencer_clip", "humor": "awkward cringe", "mechanism": "the pause before the answer",
                            "context": "none", "viewer_fit": 0.8, "viewer_reason": "dating humor, 18-29",
                            "seo_terms": ["dating"], "confidence": "medium"} for v in p["videos"]]}
    if task.startswith("You are the creative strategist"):
        proof = next(x for x in p["proof"] if x["category"] == "rizz")
        return {"concepts": [{
            "category": "rizz", "title": "Rating my friends' worst pickup lines", "record": "Three friends, one line each, I grade them.",
            "hook": "\"this line got someone blocked\"", "scenes": ["friend 1 delivers", "I grade it", "friend 3 shocks me"],
            "why_entertaining": "escalating cringe", "why_audience": "dating humor, 18-29",
            "why_return": "weekly series", "differs": "his friends, his grading", "proof_ids": [proof["id"]],
            "target_id": None, "target_angle": None, "caption": "my friends have no rizz", "hashtags": ["rizz", "pickuplines"],
            "keywords": ["pickup lines"], "duration_s": 35}]}
    if task.startswith("For each of today's video ideas"):
        return {"ideas": [{"id": i["id"], "angle": "play the strict teacher", "cultural_context": "none",
                           "humor_mechanism": "deadpan grading", "viewer_note": "stops dating-humor scrollers",
                           "caption_options": ["Get ready to dive into this game-changer — rating rizz", "rating rizz again"],
                           "remove_hashtags": [{"tag": (i["hashtags"] or ["#none"])[0], "why": "not about this video"}],
                           "remove_keywords": [], "sensitivity": "none"} for i in p["ideas"]]}
    raise AssertionError("unexpected task")


async def test_radar_with_ai_compare_mode_shows_both_sources_and_reads_every_idea(monkeypatch):
    _load_research()
    fake = install(monkeypatch, responder)
    res = await radar.build_async()
    assert res["ai"]["mode"] == "compare" and res["ai"]["research_reads"] > 0 and res["ai"]["enriched"] == res["ideas"]
    with session_scope() as db:
        ideas = db.scalars(select(RadarIdea).where(RadarIdea.run_id == res["run_id"])).all()
        srcs = [i.details["source"] for i in ideas]
        assert "ai" in srcs and "library" in srcs and len(ideas) <= 5
        for i in ideas:
            read = i.details["ai_read"]
            assert read["angle"] and read["applied"] is False  # compare mode: library ideas are not altered
            assert all("—" not in c and "game-changer" not in c.lower() for c in read["caption_options"])
        read = [bp for bp in db.scalars(select(BreakoutPost)) if bp.ai]
        assert len({bp.video_id for bp in read}) == 60  # per-run cap; the rest are read on the next run
        assert all(bp.ai["humor"] == "awkward cringe" for bp in read)
    # the creator brief is the first, cached system block of every call
    assert all(c["system"][0]["text"].startswith("CREATOR BRIEF") for c in fake.calls)


async def test_full_mode_after_feedback_validates_the_ai(monkeypatch):
    _load_research()
    install(monkeypatch, responder)
    with session_scope() as db:
        for i in range(8):
            db.add(IdeaFeedback(kind="would_record", category="rizz", format_key="ai", title=f"a{i}", snapshot={"source": "ai"}))
            db.add(IdeaFeedback(kind="would_record" if i % 2 else "too_generic", category="rizz", format_key="x",
                                title=f"l{i}", snapshot={"source": "library"}))
        db.flush()
        m = ai_tasks.mode(db)
        assert m["quality"]["validated"] and m["effective"] == "full"
    res = await radar.build_async()
    with session_scope() as db:
        ideas = db.scalars(select(RadarIdea).where(RadarIdea.run_id == res["run_id"])).all()
        assert all(i.details["ai_read"]["applied"] for i in ideas)
        assert any(any(str(x.get("why", "")).startswith("AI:") for x in i.details.get("seo_removed") or []) for i in ideas)
        assert all(any(h["tag"] == "#jaysociety" for h in i.hashtags) for i in ideas)  # the brand tag is never removed


def test_merge_ai_rules():
    base = {"type": "original_personality", "engine": "original", "label": "x", "signals": [], "famous": []}
    rep = {"type": "repost_influencer_clip", "humor": "h", "confidence": "high"}
    assert classify.merge_ai(base, rep)["type"] == "repost_influencer_clip"  # AI sure it's a repost: protects proof
    assert classify.merge_ai(base, {**rep, "confidence": "medium"})["type"] == "original_personality"
    unsure = {**base, "type": "uncertain", "engine": "uncertain"}
    assert classify.merge_ai(unsure, {"type": "original_commentary", "confidence": "medium"})["decided_by"] == "AI"
    famous = {"type": "repost_influencer_clip", "engine": "culture", "label": "x", "signals": [], "famous": ["kai cenat"]}
    assert classify.merge_ai(famous, {"type": "original_personality", "confidence": "high"})["type"] == "repost_influencer_clip"
    infl = {"type": "influencer", "engine": "influencer"}
    assert classify.merge_ai(infl, rep) is infl


async def test_lab_reading_cannot_contradict_the_statistics(monkeypatch):
    install(monkeypatch, lambda req: {"experiments": [{"key": "t", "reading": "7 PM wins!", "claims_winner": True,
                                                       "next_step": "post more"}]})
    with session_scope() as db:
        db.add(Experiment(key="t", title="t", hypothesis="h", variable="post_hour_et", arms=[], status="running",
                          result={"verdict": "Collecting posts", "arms": []}))
    r = await ai_tasks.interpret_lab(session_scope)
    assert r["corrected"] == 1
    with session_scope() as db:
        d = db.scalar(select(AIInsight).where(AIInsight.kind == "lab")).data
        assert d["experiments"][0]["claims_winner"] is False and "Collecting posts" in d["experiments"][0]["reading"]


async def test_performance_review_drops_findings_without_real_posts(monkeypatch):
    from tests.test_studio import _videos
    with session_scope() as db:
        _videos(db)
    install(monkeypatch, lambda req: {"headline": "1 PM posts win", "working": [
        {"finding": "1 PM posts beat your usual", "post_ids": ["103", "106"]},
        {"finding": "made-up pattern", "post_ids": ["999999"]}], "not_working": [], "hypotheses": [], "next_week": ["post at 1 PM"]})
    r = await ai_tasks.performance_review(session_scope)
    assert r["ok"] and r["dropped"] == 1
    with session_scope() as db:
        d = db.scalar(select(AIInsight).where(AIInsight.kind == "performance")).data
        assert [f["finding"] for f in d["working"]] == ["1 PM posts beat your usual"]


async def test_inspiration_reading_keeps_only_known_categories(monkeypatch):
    install(monkeypatch, lambda req: {"what_happens": "w", "why_it_works": ["fast hook"], "mechanism": "m",
                                      "cultural_context": "Pop the Balloon dating show", "viewer_fit": 1.4, "fit_reason": "r",
                                      "category": "cooking", "adaptation": {"title": "t", "record": "r", "scenes": ["a"],
                                                                            "hook": "h", "differs": "d"},
                                      "do_not_copy": ["their footage"]})
    with session_scope() as db:
        seed.run(db)
        a = InspirationAnalysis(url="https://www.tiktok.com/@x/video/1", status="ok", text="scene 1: ...", summary={})
        db.add(a)
        db.flush()
        aid = a.id
    r = await ai_tasks.interpret_inspiration(session_scope, aid)
    with session_scope() as db:
        a = db.get(InspirationAnalysis, aid)
        assert r["ok"] and a.ai["category"] is None and a.ai["viewer_fit"] == 1.0 and a.ai["label"] == "AI-suggested"


@pytest.mark.skipif(not media.available(), reason="ffmpeg not installed")
async def test_precheck_sends_keyframes_and_keeps_measured_checks(monkeypatch, tmp_path):
    fake = install(monkeypatch, lambda req: {"hook_read": "static first frame", "hook_strength": 14, "clarity": "c",
                                             "viewer_fit": "v", "caption_feedback": "cf", "hashtag_feedback": "hf",
                                             "fixes": ["a", "b", "c", "d", "e"], "verdict": "small_fixes"})
    key = storage.new_key(".mp4")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=size=1080x1920:rate=30:duration=6", "-c:v", "libx264", "-preset", "ultrafast",
                    str(storage.path_for(key))], check=True)
    info = media.probe(storage.path_for(key))
    with session_scope() as db:
        a = MediaAsset(kind="upload", filename="v.mp4", content_type="video/mp4", size_bytes=1, sha256="0" * 64,
                       storage_key=key, probe=info, status="stored", retention="keep")
        db.add(a)
        db.flush()
        p = ContentPackage(title="t", category="talking", source_asset_id=a.id, caption="storytime", history=[],
                           hashtags=[{"tag": "#storytime"}])
        db.add(p)
        db.flush()
        pid = p.id
    r = await ai_tasks.precheck(session_scope, pid)
    imgs = [b for b in fake.calls[0]["messages"][0]["content"] if b["type"] == "image"]
    assert len(imgs) == 4 and r["ai"]["hook_strength"] == 10 and len(r["ai"]["fixes"]) == 4
    names = {c["check"] for c in r["checks"]}
    assert "Vertical 9:16" in names and "3-6 hashtags" in names
    with session_scope() as db:
        assert db.get(ContentPackage, pid).research["precheck"]["ai"]["verdict"] == "small_fixes"
