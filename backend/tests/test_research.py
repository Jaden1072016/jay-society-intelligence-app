"""Phase 3 research: vidIQ markdown parsing, credit pacing, handle verification, comparables, timezone."""
import datetime as dt
import math
import re
from collections import Counter

from sqlalchemy import select

from jsi import budget, health, intel, normalize_vidiq as NV, radar, research, seed
from jsi.db import session_scope
from jsi.models import BreakoutPost, Creator, RadarIdea
from tests.test_jobs import Fake

OUT = open("tests/fixtures/vidiq_outliers.md").read()
VC = open("tests/fixtures/vidiq_outliers_videochat.md").read()
PROF = open("tests/fixtures/vidiq_profile.md").read()
UTC = dt.timezone.utc


def _balance(db, renewable=100, addon=20, reset_in_days=8.3, max_ren=150):
    reset = dt.datetime.now(UTC) + dt.timedelta(days=reset_in_days)
    budget.record_balance(db, "vidiq", {"type": "limited", "totalCredits": renewable + addon, "renewableCredits": renewable,
                                        "maxRenewableCredits": max_ren, "renewableResetsAt": reset.isoformat(),
                                        "addOnCredits": addon, "maxAddOnCredits": 20})


def test_parse_outliers_and_profile():
    posts = NV.parse_outliers(OUT)
    assert [p["handle"] for p in posts] == ["ishowspeed", "jasontheween"]
    j = posts[1]
    assert j["views"] == 3_500_000 and j["outlier_score"] == 71.2 and j["creator_median"] == 49_100
    assert j["followers"] == 1_700_000 and j["duration_s"] == 10 and j["video_id"] == "7686696201391066398"
    assert j["analysis"]["hook_0_3s"]["visual"].startswith("A girl in a headset")
    assert posts[0]["analysis"]["format"]["template"] == "costumed dance choreography"
    p = NV.parse_profile(PROF)
    assert p == {"handle": "lacy", "nickname": "Lacy", "followers": 5_900_000, "following": 132, "likes": 383_000_000,
                 "videos": 3_800, "verified": True, "bio_link": "https://twitch.tv/lacy"}
    assert NV.abbr_num("1,234") == 1234 and NV.abbr_num("2.5K") == 2500 and NV.abbr_num("x") is None
    assert NV.parse_profile("nothing here") is None


def test_credit_plan_paces_and_protects_addons():
    with session_scope() as db:
        _balance(db)
        plan = research.credit_plan(db)
        # fixed reserve 20 for on-demand tools; pool = 100 renewable - 20
        assert plan["reserve"] == 20 and plan["auto_pool"] == 80 and plan["days_left"] == 9
        assert plan["addon"] == 20  # never part of the pool
        # categories never researched -> one-time catch-up (30), bounded by the daily cap (20 in tests)
        assert plan["bootstrap"] and plan["today_auto"] == 20
        st = {"topics": {k: dt.datetime.now(UTC).isoformat() for k in seed.categories(db)}}
        research._save_state(db, st)
        db.flush()
        paced = research.credit_plan(db)
        assert not paced["bootstrap"] and paced["today_auto"] == 5  # 80/9 = 8.9 -> one 5-credit call
        _balance(db, renewable=100, reset_in_days=1.5)
        late = research.credit_plan(db)
        assert late["reserve_released"] and late["reserve"] == 0 and late["today_auto"] == 20  # capped by daily cap
        _balance(db, renewable=0)
        assert research.credit_plan(db)["today_auto"] == 0


def test_credit_plan_without_balance_spends_nothing():
    with session_scope() as db:
        assert research.credit_plan(db)["today_auto"] == 0


async def test_run_daily_researches_categories_before_verifying_handles():
    with session_scope() as db:
        seed.run(db)
        _balance(db)
    p = Fake({"vidiq_instagram_tiktok_outlier_search": OUT, "vidiq_tiktok_profile": PROF,
              "vidiq_tiktok_profile_videos": "## no videos"})
    res = await research.run_daily(p)
    tasks = [d["task"] for d in res["done"]]
    # 20 credits today: one weekly influencer study (their own posts), the rest on category research
    assert tasks == ["influencer_study"] + ["topic"] * 3
    cats_done = [d["category"] for d in res["done"] if d["task"] == "topic"]
    with session_scope() as db:
        cats = seed.categories(db)
    # owner's research weights: the three 15% categories first; gaming (7% / 5%) waits
    assert set(cats_done) == {"videochat", "rizz", "reactions"}
    q = next(a for t, a in p.calls if t == "vidiq_instagram_tiktok_outlier_search")
    assert q["followersMax"] == 100_000 and q["resultsPerPlatform"] == 20 and q["outlierScoreMin"] == 3.0
    assert q["query"] == cats[cats_done[0]]["research_query"] and "Global: false" in q["audienceQuery"]
    ages = cats[cats_done[0]]["audience"]["ages"]
    assert f"{ages[0]}-{ages[1]}" in q["audienceQuery"]  # each category's own audience
    assert sum(1 for _t, _a in p.calls) * 5 <= 20


async def test_influencer_study_rejects_posts_from_other_accounts():
    """A clip page's videos about a creator are never stored as that creator's own content."""
    with session_scope() as db:
        seed.run(db)
    kai = open("tests/fixtures/vidiq_profile_videos_kaicenat.md").read()
    p = Fake({"vidiq_tiktok_profile_videos": kai})
    r = await research.influencer_study(p, "dukedennis")
    assert r["videos"] == 0


async def test_run_daily_studies_one_influencer_once_research_is_fresh():
    with session_scope() as db:
        seed.run(db)
        _balance(db)
        research._save_state(db, {"topics": {k: dt.datetime.now(UTC).isoformat() for k in seed.categories(db)}})
        # only Kai is still active, so he is the one due
        for c in db.scalars(select(Creator)):
            c.active = c.handle == "kaicenat"
            c.last_collected_at = None
    kai = open("tests/fixtures/vidiq_profile_videos_kaicenat.md").read()
    p = Fake({"vidiq_instagram_tiktok_outlier_search": OUT, "vidiq_tiktok_profile": PROF,
              "vidiq_tiktok_profile_videos": kai})
    res = await research.run_daily(p)
    tasks = [d["task"] for d in res["done"]]
    assert tasks[0] == "influencer_study" and res["done"][0]["videos"] == 10 and res["done"][0]["handle"] == "kaicenat"
    assert not any(a.get("creatorHandles") for _t, a in p.calls)  # the empty creatorHandles sweep is retired
    from jsi.models import CompetitorVideoSnapshot
    with session_scope() as db:
        rows = db.scalars(select(CompetitorVideoSnapshot).where(CompetitorVideoSnapshot.provider == "vidiq_profile")).all()
        # 10 imported from the saved 2026-12-12 pull + 10 from today's study, all on @kaicenat's own profile
        assert len(rows) == 20 and {r.creator_handle for r in rows} == {"kaicenat"}
        assert all("/@kaicenat/" in r.url for r in rows)
        assert max(r.views for r in rows) == 138_200_000
    # weekly: a second run the same day does not study another creator
    res2 = await research.run_daily(p)
    assert "influencer_study" not in [d["task"] for d in res2["done"]]


def test_topic_order_follows_research_weights():
    cats = {k: {"research_weight": w} for k, w in {"a": 15, "b": 5, "c": 10, "d": 0}.items()}
    assert research.topic_order(cats, {}) == ["a", "c", "b"]  # weight 0 is never researched
    st = {"topics": {"a": "2026-12-01", "c": "2026-12-01", "b": "2026-12-01"}, "topic_calls": {"a": 3, "c": 1, "b": 1}}
    assert research.topic_order(cats, st)[0] == "c"  # 1 call per 10% is furthest behind
    st2 = {"topics": {"a": "2026-12-01"}, "topic_calls": {"a": 1}}
    assert research.topic_order(cats, st2)[:2] == ["c", "b"]  # never-researched first


async def test_topic_tiers_rotate_per_category():
    with session_scope() as db:
        seed.run(db)
    p = Fake({"vidiq_instagram_tiktok_outlier_search": OUT})
    for _ in range(4):
        await research.topic_research(p, "gta")
    assert [a["followersMax"] for _t, a in p.calls] == [100_000, 25_000, 5_000, 100_000]


async def test_not_found_handle_gets_alternate():
    with session_scope() as db:
        seed.run(db)
    p = Fake({"vidiq_tiktok_profile": lambda a: "Profile not found"})
    r = await research.verify_handle(p, "rakai")
    assert r["status"] == "not_found" and r["alternate"] == "2xrakai"
    with session_scope() as db:
        old = db.scalar(select(Creator).where(Creator.handle == "rakai"))
        assert old.active is False and old.handle_status == "not_found"
        assert db.scalar(select(Creator).where(Creator.handle == "2xrakai")).handle_status == "unverified"


def _fresh(md: str) -> str:
    """Fixture dates relative to today so the 30-day evidence window holds whenever tests run."""
    day = (dt.datetime.now(UTC) - dt.timedelta(days=5)).date().isoformat()
    return re.sub(r"posted \d{4}-\d{2}-\d{2}", f"posted {day}", md)


async def test_radar_ideas_need_original_creator_proof_and_carry_a_full_brief():
    with session_scope() as db:
        seed.run(db)
    p = Fake({"vidiq_instagram_tiktok_outlier_search": _fresh(VC)})
    r = await research.topic_research(p, "videochat")
    assert r["posts"] == 8
    with session_scope() as db:
        out = radar.build(db)
        # monkeys-and-humans, random children and nail-auction videos are rejected before ranking
        assert out["rejected"].get("excluded", 0) == 3 and out["eligible_breakouts"] == 5
        # the Cuffem, Kai and Lacy clips are culture; the hurricane-tagged compilation is faceless: none is proof
        assert out["engines"] == {"original": 1, "culture": 4}
        ideas = db.scalars(select(RadarIdea).order_by(RadarIdea.rank)).all()
    assert len(ideas) == 1
    vc = ideas[0]
    assert vc.category == "videochat" and vc.evidence_level == "researched" and vc.kind == "original_format"
    d = vc.details
    for k in ("concept", "record", "instructions", "entertainment", "why_audience", "why_return", "why_fit",
              "opportunity", "inspiration", "trend_evidence", "hook", "duration", "caption", "hashtags", "keywords"):
        assert d.get(k), k
    assert [x["handle"] for x in d["inspiration"]] == ["nephew.quin"]  # only the original creator is proof
    assert all(x["engine"] == "original" for x in d["inspiration"])
    assert "monkey" in d["concept"].lower()
    assert vc.hook and vc.post_time_et and vc.sound and vc.hashtags[-1]["tag"] == "#jaysociety"
    assert vc.confidence != "high"  # one creator, one video: never high
    assert set(vc.components) == set(radar.WEIGHTS)
    assert vc.components["viewer_alignment"]["label"] == "inferred" and vc.components["viewer_alignment"]["value"] < 1
    # SEO: nothing generic, truncated or about someone else
    tags = [h["tag"] for h in vc.hashtags]
    assert "#fyp" not in tags and "#funny" not in tags and not any(t.startswith("#str") and t != "#strangers" for t in tags)


async def test_radar_does_not_build_ideas_from_compilations_or_reposts():
    with session_scope() as db:
        seed.run(db)
    only_bad = _fresh(VC).split("**@33intheclip**")[0]  # hurricane-tagged video chat compilation + 3 off-brand videos
    p = Fake({"vidiq_instagram_tiktok_outlier_search": only_bad})
    await research.topic_research(p, "videochat")
    with session_scope() as db:
        out = radar.build(db)
    assert out["eligible_breakouts"] == 1 and out["engines"] == {"culture": 1} and out["researched"] == 0


def test_contrast_compares_breakout_with_ordinary_posts():
    vids = [{"video_id": str(i), "views": v, "duration_s": d, "caption": "gm #fyp"}
            for i, (v, d) in enumerate([(3000, 60), (4000, 55), (2500, 70), (3500, 65)])]
    bd = {"video_id": "x", "views": 528_000, "duration_s": 20, "caption": "she gave me wings and called me mother in the same breath #omegle"}
    c = research.contrast_stats(bd, vids)
    assert c["available"] and c["ordinary_median_views"] == 3250
    assert any("shorter than usual" in n for n in c["differences"])
    assert any("caption tells the story" in n for n in c["differences"])
    assert research.contrast_stats(bd, vids[:2])["available"] is False


def test_timezone_fit_prefers_utc_for_international_mix():
    countries = [{"key": "US", "pct": 0.183}, {"key": "DZ", "pct": 0.142}, {"key": "MM", "pct": 0.093},
                 {"key": "IQ", "pct": 0.051}, {"key": "MN", "pct": 0.061}]
    obs = {h: 100 + 40 * math.cos((h - 20.5) / 24 * 2 * math.pi) for h in range(24)}
    fit = intel.activity_timezone_fit(obs, countries)
    assert fit["basis"] == "UTC" and fit["fit_utc"] > fit["fit_et"]
    us_only = [{"key": "US", "pct": 0.9}]
    et_obs = {h: intel.DIURNAL[h] * 100 for h in range(24)}  # a US audience reported on local clock
    assert intel.activity_timezone_fit(et_obs, us_only)["basis"] == "America/New_York"
    assert intel.activity_timezone_fit({}, countries)["label"] == "hypothesis"


def test_health_report_runs_on_empty_and_seeded_db():
    with session_scope() as db:
        seed.run(db)
        rep = health.report(db)
    assert rep["counts"]["creators"] == 13 and isinstance(rep["checks"], list)
    assert any(c["check"] == "watchlist handles verified" and not c["ok"] for c in rep["checks"])


def test_short_url_validation():
    assert research.valid_short_url("https://www.tiktok.com/@a/video/123")
    assert research.valid_short_url("https://vm.tiktok.com/ZMabc123/")
    assert not research.valid_short_url("https://evil.example.com/@a/video/1")
    assert not research.valid_short_url("javascript:alert(1)")


def test_research_audit_logs_cached_research_without_provider_calls(db_session=None):
    import datetime as dt
    from jsi import research_audit, seed
    from jsi.db import session_scope
    from jsi.models import BreakoutPost
    t = dt.datetime.now(dt.timezone.utc)
    with session_scope() as db:
        seed.run(db)
        for i, (cap, conc) in enumerate([("gta rp chaos #gta", "A streamer reacts to chaotic GTA RP voice chat"),
                                         ("cute monkeys and humans", "Monkeys and humans play together")]):
            db.add(BreakoutPost(video_id=f"v{i}", query_key="gta", source="topic", handle=f"h{i}", url=f"https://x/{i}",
                                caption=cap, views=100000, outlier_score=50.0, creator_median=2000, followers=3000,
                                posted_at=t - dt.timedelta(days=3), analysis={"concept": conc}, first_seen_at=t, observed_at=t))
    with session_scope() as db:
        out = research_audit.run(db)
    assert out["stored"] >= 2
