"""Phase 3 research: vidIQ markdown parsing, credit pacing, handle verification, comparables, timezone."""
import datetime as dt
import math

from sqlalchemy import select

from jsi import budget, health, intel, normalize_vidiq as NV, radar, research, seed
from jsi.db import session_scope
from jsi.models import BreakoutPost, Creator, RadarIdea
from tests.test_jobs import Fake

OUT = open("tests/fixtures/vidiq_outliers.md").read()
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
        # reserve 30% of 150 = 45; pool = 100-45 = 55 (also bounded by monthly cap 100 - reserve share)
        assert plan["reserve"] == 45 and plan["auto_pool"] == 55 and plan["days_left"] == 9
        assert plan["today_auto"] == 5  # 55/9 = 6.1 -> one 5-credit call; leftovers roll forward
        assert plan["addon"] == 20  # never part of the pool
        _balance(db, renewable=100, reset_in_days=1.5)
        late = research.credit_plan(db)
        assert late["reserve_released"] and late["reserve"] == 0 and late["today_auto"] == 20  # capped by daily cap
        _balance(db, renewable=0)
        assert research.credit_plan(db)["today_auto"] == 0


def test_credit_plan_without_balance_spends_nothing():
    with session_scope() as db:
        assert research.credit_plan(db)["today_auto"] == 0


async def test_run_daily_verifies_then_researches():
    with session_scope() as db:
        seed.run(db)
        _balance(db)
        unverified = sorted(c.handle for c in db.scalars(select(Creator).where(Creator.handle_status == "unverified")))
    assert "pontiacmadeddg" not in unverified and "ddg" not in unverified and "lacy" not in unverified
    sweep_md = OUT.replace("@jasontheween", "@fanum").replace("Twitch-Jasontheween", "x")

    def outlier(args):
        return sweep_md if args.get("creatorHandles") else OUT

    def profile(args):
        if args["handle"] == "rakai":
            return "Profile not found for @rakai"
        return PROF.replace("@lacy", "@" + args["handle"])
    p = Fake({"vidiq_instagram_tiktok_outlier_search": outlier, "vidiq_tiktok_profile": profile})
    res = await research.run_daily(p)
    tasks = [d["task"] for d in res["done"]]
    assert tasks[0] == "verify_sweep" and tasks.count("verify_profile") == 3  # verify budget 20 = sweep + 3 profiles
    assert "fanum" in res["done"][0]["confirmed"]
    with session_scope() as db:
        fan = db.scalar(select(Creator).where(Creator.handle == "fanum"))
        assert fan.handle_status == "verified" and fan.followers == 1_700_000
        assert db.scalar(select(BreakoutPost).where(BreakoutPost.query_key == "watchlist"))
    # every call stayed within the plan
    assert sum(1 for t, _ in p.calls) * 5 <= 20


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


async def test_topic_research_stores_and_radar_cites_comparables():
    with session_scope() as db:
        seed.run(db)
    p = Fake({"vidiq_instagram_tiktok_outlier_search": OUT})
    r = await research.topic_research(p, "streaming")
    assert r["posts"] == 2 and r["new"] == 2
    args = p.calls[0][1]
    assert args["platforms"] == ["tiktok"] and args["audienceQuery"].startswith("Culture/Region:")
    with session_scope() as db:
        out = radar.build(db)
        assert out["ideas"] >= 1
        ideas = db.scalars(select(RadarIdea)).all()
        bf = [i for i in ideas if i.kind == "breakout_format"]
        assert bf, "breakout formats become ideas"
        i = bf[0]
        assert any(e.get("ref", "").startswith("https://www.tiktok.com/") for e in i.evidence)
        assert any(e.get("kind") == "comparables" for e in i.evidence)
        assert i.hook.startswith("Like @")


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
