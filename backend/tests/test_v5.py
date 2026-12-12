"""V5: owner feedback, specific reaction targets, posting-time evidence, influencer intelligence from own posts."""
import datetime as dt
import json
from types import SimpleNamespace as NS

from sqlalchemy import select

from jsi import feedback, influencers, intel, radar, seed, targets
from jsi.db import session_scope
from jsi.models import CompetitorVideoSnapshot, IdeaFeedback, RadarIdea, RadarRun

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
FIX = "tests/fixtures/prod_breakouts_2026-12-12.json"


def _cached():
    rows = json.load(open(FIX))
    items = []
    for i, r in enumerate(rows):
        a = r["analysis"] or {}
        f, h = a.get("format") or {}, a.get("hook_0_3s") or {}
        d = {"id": i, "video_id": r["video_id"], "handle": r["handle"], "url": r["url"], "caption": r["caption"],
             "views": r["views"], "outlier_score": r["outlier"], "creator_median": r["median"],
             "followers": r["followers"], "duration_s": r["duration_s"], "posted_at": r["posted"],
             "concept": a.get("concept"), "hook_visual": h.get("visual"), "template": f.get("template"),
             "style": f.get("style"), "query_key": r["search"], "observed_at": r["observed"]}
        raw = {"handle": r["handle"], "caption": r["caption"], "analysis": a, "followers": r["followers"]}
        items.append((raw, d, r["search"], dt.datetime.fromisoformat(r["posted"]) if r["posted"] else None))
    g = radar.gather_items(items, dict(seed.CATEGORIES), dict(seed.AUDIENCE_PROFILE),
                           {h: l for h, l in seed.WATCHLIST_SEED}, NOW)
    return g, radar.candidates(g, {}, NOW)


def _fb(kind, cat, fmt, title="x", days=1):
    return NS(kind=kind, category=cat, format_key=fmt, title=title, created_at=NOW - dt.timedelta(days=days))


def test_feedback_effects_are_capped_decay_and_explained():
    eff = feedback.effects([_fb("not_my_style", "rizz", "dating_take")] * 5 + [_fb("would_record", "gta", "rp_self_react")]
                           + [_fb("not_my_style", "rizz", "dating_skit", days=120)], NOW)
    assert eff["format"][("rizz", "dating_take")] == -20  # capped
    assert ("rizz", "dating_skit") not in eff["format"]  # older than 90 days: ignored
    s, notes = feedback.adjust(80, "rizz", "dating_take", eff)
    assert s < 80 and notes and "not my style" in notes[0]
    s2, _ = feedback.adjust(80, "gta", "rp_self_react", eff)
    assert s2 > 80


def test_already_done_removes_that_version_and_not_my_style_lowers_rank():
    g, cands = _cached()
    radar.specify(cands, g["pool"], NOW, "2026-12-12")
    base = {c["arch"]["key"]: c["score"] for c in cands}
    g, cands = _cached()
    eff = feedback.effects([_fb("already_done", "rizz", "dating_skit", "Skit: me texting vs. me on the actual date"),
                            _fb("not_my_style", "rizz", "dating_take")], NOW)
    radar.specify(cands, g["pool"], NOW, "2026-12-12", eff)
    picked, held = radar.pick(cands, seed.AUDIENCE_PROFILE["content_preferences"], 12)
    assert "dating_skit" not in [p["arch"]["key"] for p in picked]
    assert any(h["arch"]["key"] == "dating_skit" and "already done" in h["why"] for h in held)
    take = next(c for c in cands if c["arch"]["key"] == "dating_take")
    assert take["score"] == round(base["dating_take"] - 8 - 2, 1) and len(take["feedback_applied"]) == 2  # format + category


def test_reaction_idea_names_the_actual_video_or_is_held_back():
    g, cands = _cached()
    radar.specify(cands, g["pool"], NOW, "2026-12-12")
    c = next(c for c in cands if c["arch"]["key"] == "transformative_commentary")
    t = c["target"]
    assert t and t["url"].startswith("https://www.tiktok.com/@balloonclips2025/")
    assert t["engine"] != "original"  # small creators' originals are proof, not roast material
    assert "293.5K" in c["variant"]["title"] and t["url"] in c["variant"]["record"]
    assert "day(s) ago" in t["opportunity"] and t["angle"]
    b = radar.brief(c, g, [], [], "2026-12-12")
    assert b["target"]["url"] == t["url"]
    tags = [h["tag"] for h in b["hashtags"]]
    assert "#streetinterview" in tags and "#skit" not in tags  # SEO follows the clip, not the generic variant
    # no fresh targets -> the reaction idea is held back instead of shown as a generic "react to a viral skit"
    g2, c2 = _cached()
    later = NOW + dt.timedelta(days=30)
    radar.specify(c2, g2["pool"], later, "2026-12-12")
    c = next(c for c in c2 if c["arch"]["key"] == "transformative_commentary")
    assert c["target"] is None and "no fresh" in c["hold"]


def test_targets_skip_reactions_and_small_originals():
    g, _ = _cached()
    for t in targets.candidates(g["pool"], NOW):
        assert t["engine"] != "original" and t["age_days"] <= 14 and t["views"] >= 100_000
        assert not targets.is_reaction({"concept": t["concept"]})


def test_every_format_has_specific_scenes():
    from jsi import concepts
    for cat, archs in concepts.LIBRARY.items():
        for a in archs:
            for v in a["variants"]:
                if not a.get("needs_target"):
                    assert v.get("beats"), (cat, v["title"])


def test_posting_time_evidence_explains_the_slot():
    timing = {"best_window_et": "13:00", "experiment_slots_et": ["16:00", "19:00"], "confidence": "medium",
              "windows": [{"post_at_et": "13:00", "peak_hour_et": "14:00", "activity": 812.5, "own_index": None},
                          {"post_at_et": "20:00", "peak_hour_et": "21:00", "activity": 790.0, "own_index": 1.4}],
              "activity_timezone": {"used": "UTC", "overridden": False}}
    e = intel.slot_evidence(timing, "13:00")
    assert e["label"] == "estimated" and "14:00" in e["why"][0] and "812.5" in e["why"][0]
    assert any("rule of thumb" in w for w in e["why"]) and any("time zone" in w for w in e["why"])
    t = intel.slot_evidence(timing, "16:00")
    assert t["label"] == "test" and "no evidence yet" in t["why"][0]


def test_influencer_profile_uses_only_their_own_posts():
    with session_scope() as db:
        seed.run(db)  # imports the saved 2026-12-12 @kaicenat pull once
        seed.run(db)
        rows = db.scalars(select(CompetitorVideoSnapshot).where(CompetitorVideoSnapshot.creator_handle == "kaicenat")).all()
        assert len(rows) == 10 and all("/@kaicenat/" in r.url for r in rows)
        db.add(CompetitorVideoSnapshot(creator_handle="kaicenat", video_id="1", observed_at=NOW, views=5,
                                       url="https://www.tiktok.com/@kaicenatclips/video/1", provider="vidiq_profile"))
        db.flush()
        prof = influencers.all_profiles(db)
        k = next(p for p in prof if p["handle"] == "kaicenat")
        assert k["videos"] == 10 and k["photo_posts"] >= 1 and k["label"] == "measured"
        assert any("stream" in f for f in k["facts"])


def test_feedback_api_records_learns_and_undoes():
    from fastapi.testclient import TestClient
    from jsi.api.app import app
    c = TestClient(app, base_url="https://jsi.example.test")
    csrf = c.post("/api/auth/login", json={"password": "correct horse battery staple"}).json()["csrf"]
    c.headers.update({"x-csrf-token": csrf})
    with session_scope() as db:
        run = RadarRun(date_et=NOW.date(), inputs={}, timing={}, algorithm_version=radar.VERSION)
        db.add(run)
        db.flush()
        i = RadarIdea(run_id=run.id, rank=1, category="rizz", kind="original_format", title="My dating icks, ranked",
                      action="x", score=80, confidence="high", components={}, evidence=[],
                      details={"format": "dating_take", "record": "x"})
        db.add(i)
        db.flush()
        iid = i.id
    r = c.post(f"/api/ideas/{iid}/feedback", json={"kind": "not_my_style", "note": "too try-hard"})
    assert r.status_code == 200 and r.json()["idea"]["status"] == "dismissed"
    assert r.json()["idea"]["feedback"][0]["kind"] == "not_my_style"
    assert c.post(f"/api/ideas/{iid}/feedback", json={"kind": "bogus"}).status_code == 422
    s = c.get("/api/feedback").json()
    assert s["summary"]["formats"]["rizz/dating_take"] == -8
    fid = r.json()["id"]
    assert c.delete(f"/api/feedback/{fid}").status_code == 200
    assert c.get("/api/feedback").json()["summary"]["votes"] == 0
    with session_scope() as db:
        assert db.get(IdeaFeedback, fid).active is False and db.get(RadarIdea, iid).status == "new"


# ------------------------------------------------------------------------------- hybrid AI layer
def _proto():
    return json.load(open("tests/fixtures/ai_concepts_prototype_2026-12-12.json"))["concepts"]


def test_ai_layer_is_off_by_default():
    from jsi import ai
    with session_scope() as db:
        seed.run(db)
        on, why = ai.available(db)
    assert on is False and ("ANTHROPIC_API_KEY" in why or "turned off" in why)


def test_ai_concepts_are_validated_against_the_research():
    from jsi import ai
    g, cands = _cached()
    payload, ids = ai.ideas_payload(g, NOW, [], [])
    assert payload["proof"] and all(p["id"] in ids for p in payload["proof"])
    eff = feedback.effects([], NOW)
    prefs = seed.AUDIENCE_PROFILE["content_preferences"]
    good = _proto()
    ok, bad = ai.validate(good, g, ids, {}, NOW, eff, prefs)
    assert len(ok) == 4 and not bad and all(c["source"] == "ai" for c in ok)
    react = next(c for c in ok if c["target"])
    assert "balloonclips2025" in react["target"]["url"] and "coach" in react["target"]["angle"]
    bogus = [dict(good[0], proof_ids=[999]), dict(good[0], category="astrology"),
             dict(good[2], target_id=36),  # an original small creator's video is not roast material
             dict(good[0], category="dance"),  # proof is from another category
             dict(good[0], proof_ids=[21])]  # a culture clip cannot be proof
    ok2, bad2 = ai.validate(bogus, g, ids, {}, NOW, eff, prefs)
    assert not ok2 and len(bad2) == 5
    done = feedback.effects([_fb("already_done", "rizz", "ai", good[0]["title"])], NOW)
    ok3, bad3 = ai.validate([good[0]], g, ids, {}, NOW, done, prefs)
    assert not ok3 and "already done" in bad3[0]["why"]


def test_hybrid_pick_keeps_one_idea_per_clip_and_gives_ai_one_trial_slot():
    from jsi import ai
    g, cands = _cached()
    _, ids = ai.ideas_payload(g, NOW, [], [])
    ok, _ = ai.validate(_proto(), g, ids, {}, NOW, feedback.effects([], NOW), seed.AUDIENCE_PROFILE["content_preferences"])
    radar.specify(cands, g["pool"], NOW, "2026-12-12")
    picked, held = radar.pick(sorted(cands + ok, key=lambda x: -x["score"]), seed.AUDIENCE_PROFILE["content_preferences"], 12)
    urls = [p["target"]["url"] for p in picked if p.get("target")]
    assert len(urls) == len(set(urls)) == 1
    assert len(picked) <= 5 and sum(1 for p in picked if p.get("source") == "ai") == 1
    assert any("same clip" in h["why"] for h in held)


def test_ai_cost_math_and_settings_limits():
    from jsi import ai, validate
    assert abs(ai.cost_usd("claude-haiku-5-5", {"input_tokens": 1_000_000, "output_tokens": 1_000_000}) - 0.60) < 1e-9
    assert ai.cost_usd("claude-haiku-5-5", {"cache_read_input_tokens": 1_000_000}) < 0.011
    e = ai.estimate()
    assert e["ideas_per_month"] < 0.5 and e["classify_1000"] < 0.15
    assert validate.ai_engine({"enabled": True, "monthly_usd_cap": 2}) == {"enabled": True, "monthly_usd_cap": 2}
    for bad in ({"monthly_usd_cap": 50}, {"model": "gpt-5"}, {"surprise": 1}, {"enabled": "yes"}):
        try:
            validate.ai_engine(bad)
            raise AssertionError(bad)
        except validate.Invalid:
            pass


def test_influencer_context_only_cites_posts_that_beat_the_creators_normal(monkeypatch):
    from types import SimpleNamespace as NS

    from jsi import influencers, radar
    rows = [NS(views=v, url=u, caption=c) for v, u, c in [
        (9_000_000, "https://www.tiktok.com/@kaicenat/video/1", "reacting to the funniest rizz fails"),
        (700_000, "https://www.tiktok.com/@kaicenat/photo/2", "watching rizz reaction stream today 6pm"),
        (300_000, "https://www.tiktok.com/@kaicenat/video/3", "rizz reaction part 2"),
        (5_000_000, "https://www.tiktok.com/@kaicenat/video/4", "minecraft marathon"),
        (4_000_000, "https://www.tiktok.com/@kaicenat/video/5", "#kaicenat")]]
    monkeypatch.setattr(influencers, "latest_rows", lambda db, handles, days=45: {"kaicenat": rows})
    cats = {"rizz": {"include_terms": ["rizz"]}}
    out = radar.influencer_patterns(None, cats, {"kaicenat": "Kai Cenat"}, dt.datetime.now(dt.timezone.utc))
    assert [x["url"][-1] for x in out["rizz"]] == ["1"]  # the photo post and the below-median video are not evidence
