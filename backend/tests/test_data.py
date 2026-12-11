"""Normalizers (real response shapes), budget guard, radar build."""
import datetime as dt
import json
import threading

import pytest

from jsi import budget, normalize as N, normalize_vidiq as NV
from jsi.db import session_scope

UTC = dt.timezone.utc


def fx(name):
    return json.load(open(f"tests/fixtures/{name}"))["data"]


def test_account_normalizer_real_shape():
    snap, days = N.account(fx("tiktok_account.json"))
    assert snap["followers_count"] == 1514 and snap["total_likes"] == 803
    assert snap["audience_ages"][0] == {"key": "25-34", "pct": 0.379}  # sorted desc
    assert snap["username"] is None and snap["display_name"] is None  # not requested -> None, not ""
    assert [d["date"].isoformat() for d in days] == ["2026-12-07", "2026-12-09"]
    d9 = days[1]
    assert d9["comments"] is None  # absent in payload -> NULL, never 0
    assert d9["likes"] == 15
    assert [h["hour"] for h in d9["audience_activity"]] == [19, 20]


def test_zero_fill_does_not_overwrite_observed_value():
    merged, over = N.merge_daily({"video_views": 40, "likes": 3}, {"date": None, "video_views": 0, "likes": 4})
    assert merged["video_views"] == 40 and merged["likes"] == 4
    assert over == {"video_views": {"kept": 40, "ignored": 0}}


def test_post_normalizer_and_hash():
    vids, cursor, more = N.post_page(fx("tiktok_posts.json"))
    assert len(vids) == 3 and more is False
    t = dt.datetime(2026, 12, 11, tzinfo=UTC)
    parsed = [N.post(v, t) for v in vids]
    assert parsed[2] is None  # non-numeric id rejected
    video, snap = parsed[1]
    assert video["item_id"] == "7714118523739540749"
    assert video["create_time"].year == 2026
    assert video["thumbnail_url"] is None  # signed CDN URLs are never stored
    assert snap["video_views"] == 1063 and snap["full_video_watched_rate"] == 0.3233
    assert snap["retention"][0] == {"s": 0.0, "pct": 1.0}
    assert snap["audience_countries"] == [{"key": "US", "pct": 0.959}]
    assert parsed[0][1]["audience_countries"] is None  # empty list -> unknown
    v2, s2 = N.post(vids[1], t + dt.timedelta(hours=6))
    assert s2["metrics_hash"] == snap["metrics_hash"]  # same metrics -> dedup


def test_hashtags_keywords_cml():
    tags = N.hashtags({"suggestions": [{"name": "rizz", "post_count": 2122009, "view_count": 104857648363},
                                       {"name": "#rizzler", "post_count": "278979", "view_count": None}, {"bad": 1}]})
    assert tags[1] == {"name": "rizzler", "rank": 2, "post_count": 278979, "view_count": None}
    assert N.keywords({"search_keywords": ["gta rp", "GTA RP", "  gta  6 ", 5]}) == ["gta rp", "gta 6"]
    tracks = N.cml({"list": [{"commercial_music_id": "1", "commercial_music_name": "Song", "artist": "A", "rank_position": "3",
                              "genres": ["HIP_HOP"], "trending_history": [{"date": f"2026-12-0{i}", "rank_position_daily": str(10 - i)} for i in range(1, 8)]}]})
    assert tracks[0]["rank"] == 3 and tracks[0]["rank_history"][0]["date"] == "2026-12-01"
    assert N.cml_momentum(tracks[0]["rank_history"]) > 0  # climbing


def test_comments_store_no_identity():
    rows = N.comments({"comments": [{"comment_id": "c1", "text": "how did you edit this?", "likes": 4, "replies": 0,
                                     "display_name": "Person", "username": "person", "user_id": "u1"}]})
    assert rows[0]["is_question"] and len(rows[0]["comment_key"]) == 64
    assert set(rows[0]) == {"comment_key", "created_at", "text", "likes", "replies", "is_question", "is_owner"}


def test_vidiq_tolerant_normalizer():
    payload = {"content": [{"type": "text", "text": json.dumps({"videos": [
        {"url": "https://www.tiktok.com/@x/video/1", "id": "1", "views": 120000, "likes": 9000, "duration": 14,
         "caption": "gta rp funny", "postedAt": "2026-12-01T10:00:00Z"}]})}]}
    v = NV.creator_videos(payload)
    assert v[0]["video_id"] == "1" and v[0]["views"] == 120000 and v[0]["duration_s"] == 14.0
    assert v[0]["posted_at"] == dt.datetime(2026, 12, 1, 10, tzinfo=UTC)


# ---------------------------------------------------------------- budget guard
def test_budget_caps_and_per_call():
    with session_scope() as db:
        b = budget.ensure_budget(db, "vidiq")
        b.daily_cap, b.monthly_cap, b.per_call_max = 10, 100, 10
    with session_scope() as db:
        budget.reserve(db, "vidiq", 5)
    with session_scope() as db:
        budget.reserve(db, "vidiq", 5)
    with pytest.raises(budget.BudgetRefused, match="daily cap"):
        with session_scope() as db:
            budget.reserve(db, "vidiq", 5)
    with pytest.raises(budget.BudgetRefused, match="per-call"):
        with session_scope() as db:
            budget.reserve(db, "vidiq", 11)


def test_budget_release_returns_unused():
    with session_scope() as db:
        b = budget.ensure_budget(db, "vidiq")
        b.daily_cap = 10
    with session_scope() as db:
        rid = budget.reserve(db, "vidiq", 10)
    with session_scope() as db:
        budget.settle(db, "vidiq", rid, 10, 0, None)  # provider error: nothing spent
    with session_scope() as db:
        budget.reserve(db, "vidiq", 10)


def test_budget_respects_provider_balance():
    with session_scope() as db:
        budget.record_balance(db, "vidiq", {"totalCredits": 3, "renewableResetsAt": "2027-01-01T00:00:00Z"})
    with pytest.raises(budget.BudgetRefused, match="balance"):
        with session_scope() as db:
            budget.reserve(db, "vidiq", 5)


def test_budget_concurrent_reservations_cannot_overspend():
    with session_scope() as db:
        b = budget.ensure_budget(db, "vidiq")
        b.daily_cap, b.monthly_cap = 20, 100
    ok, refused = [], []

    def worker():
        try:
            with session_scope() as db:
                budget.reserve(db, "vidiq", 5)
            ok.append(1)
        except budget.BudgetRefused:
            refused.append(1)
    ts = [threading.Thread(target=worker) for _ in range(10)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(ok) == 4 and len(refused) == 6


def test_disabled_budget_refuses():
    with session_scope() as db:
        budget.ensure_budget(db, "vidiq").enabled = False
    with pytest.raises(budget.BudgetRefused, match="disabled"):
        with session_scope() as db:
            budget.reserve(db, "vidiq", 5)


# ---------------------------------------------------------------- radar end-to-end on stored data
def _populate():
    from jsi import seed
    from jsi.models import (AccountDaily, CompetitorVideoSnapshot, Creator, HashtagSnapshot, OwnVideo, OwnVideoSnapshot,
                            SearchSnapshot, SoundSnapshot)
    now = dt.datetime.now(UTC)
    with session_scope() as db:
        seed.run(db)
        _snap, days = N.account(fx("tiktok_account.json"))
        for d in days:
            db.add(AccountDaily(first_observed_at=now, last_observed_at=now, **d))
        for i, (cap, views) in enumerate([("gta rp chaos #gtarp", 3000), ("gta 6 trailer reaction #gtavi", 2400),
                                          ("gym day", 150), ("rizz on omegle", 400), ("streamer clips #kaicenat", 300),
                                          ("dance trend", 90)]):
            vid = str(7714000000000000000 + i)
            db.add(OwnVideo(item_id=vid, caption=cap, create_time=now - dt.timedelta(days=i + 1), first_seen_at=now,
                            last_seen_at=now))
            db.flush()
            s = {"video_views": views, "reach": views, "likes": views // 50, "full_video_watched_rate": 0.2}
            db.add(OwnVideoSnapshot(item_id=vid, observed_at=now, confirmed_until=now, metrics_hash=N.metrics_hash(s), **s))
        for day in (2, 1, 0):
            at = now - dt.timedelta(days=day)
            db.add(SearchSnapshot(observed_at=at, kind="related", seed="gta rp",
                                  keywords=(["gta rp funny moments", "gta rp police"] if day else ["gta rp police", "gta rp funny moments"])
                                  + ["gta rp servers"]))
            db.add(SearchSnapshot(observed_at=at, kind="general", seed=None,
                                  keywords=["Colorful Christmas Mantel Decor", "Fortnite Doki Doki Forever Dance trend"]))
        db.add(HashtagSnapshot(observed_at=now, seed="gta rp", name="gtarp", rank=1, post_count=900000, view_count=5_000_000_000))
        db.add(HashtagSnapshot(observed_at=now, seed="gta rp", name="gtarppolice", rank=2, post_count=12000, view_count=90_000_000))
        db.add(HashtagSnapshot(observed_at=now, seed="gta rp", name="gta", rank=3, post_count=9_000_000, view_count=90_000_000_000))
        hist = [{"date": (now.date() - dt.timedelta(days=6 - i)).isoformat(), "rank": 30 - i * 4} for i in range(7)]
        db.add(SoundSnapshot(observed_at=now, country="US", date_range="7DAY", commercial_music_id="m1", name="Climber",
                             artist="Artist", rank=6, rank_history=hist))
        for i, v in enumerate([100_000, 120_000, 90_000, 110_000, 700_000]):
            db.add(CompetitorVideoSnapshot(creator_handle="kaicenat", video_id=f"k{i}", observed_at=now, views=v,
                                           caption="gta rp police chase" if v > 500_000 else "stream",
                                           posted_at=now - dt.timedelta(days=2)))


def test_radar_builds_ranked_evidence_backed_ideas():
    from sqlalchemy import select

    from jsi import radar
    from jsi.models import RadarIdea, RadarRun
    _populate()
    with session_scope() as db:
        res = radar.build(db)
    assert res["ideas"] >= 3
    with session_scope() as db:
        run = db.scalars(select(RadarRun)).one()
        ideas = db.scalars(select(RadarIdea).order_by(RadarIdea.rank)).all()
        assert run.timing["experiment_slots_et"] == ["16:00", "19:00"]
        scores = [i.score for i in ideas]
        assert scores == sorted(scores, reverse=True)
        kinds = {i.kind for i in ideas}
        assert {"search_trend", "sound", "creator_format"} <= kinds
        titles = " ".join(i.title.lower() for i in ideas)
        assert "christmas mantel" not in titles  # off-audience trend filtered
        for i in ideas:
            assert i.evidence and all(e["label"] in ("measured", "estimated", "hypothesis") for e in i.evidence)
            assert set(i.components) == {"trend_momentum", "creator_breakout", "audience_relevance", "own_history",
                                         "competition", "feasibility"}
            assert abs(sum(c["weight"] for c in i.components.values()) - 1.0) < 1e-9
            assert i.hashtags[-1]["tag"] == "#jaysociety"
            assert i.post_time_et
        gta = [i for i in ideas if i.category == "gta"]
        assert gta and gta[0].components["own_history"]["value"] > 0.5  # GTA is the account's best category


def test_health_report_tolerates_days_without_activity():
    """Production regression: days with no hourly activity are stored as JSON null."""
    from jsi import health
    from jsi.models import AccountDaily
    now = dt.datetime.now(UTC)
    with session_scope() as db:
        db.add(AccountDaily(date=dt.date(2026, 12, 1), first_observed_at=now, last_observed_at=now, audience_activity=None))
        db.add(AccountDaily(date=dt.date(2026, 12, 2), first_observed_at=now, last_observed_at=now,
                            audience_activity=[{"hour": h, "count": 1} for h in range(24)]))
    with session_scope() as db:
        rep = health.report(db)
    assert rep["null_rates"]["day.activity"] == 0.5
    assert next(c for c in rep["checks"] if c["check"] == "activity has 24 hours")["ok"]
