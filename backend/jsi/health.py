"""Data health report: what the collector actually stored, without PII. Logged after every daily
run (so production can be verified from Railway logs) and served at /api/health/data."""
from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select

from . import intel
from .models import (
    AccountDaily, AccountSnapshot, BreakoutPost, CategoryBenchmark, CommentInsight, CompetitorVideoSnapshot, Creator,
    HashtagSnapshot, OwnVideo, OwnVideoSnapshot, ProviderCall, RadarIdea, RadarRun, SearchSnapshot, SoundExample,
    SoundSnapshot,
)

TABLES = [AccountSnapshot, AccountDaily, OwnVideo, OwnVideoSnapshot, SearchSnapshot, HashtagSnapshot, SoundSnapshot,
          SoundExample, CommentInsight, CategoryBenchmark, Creator, CompetitorVideoSnapshot, BreakoutPost, RadarRun,
          RadarIdea, ProviderCall]


def _null_rate(db, model, col) -> float | None:
    total = db.scalar(select(func.count()).select_from(model))
    if not total:
        return None
    nulls = db.scalar(select(func.count()).select_from(model).where(col.is_(None)))
    return round(nulls / total, 3)


def report(db) -> dict:
    counts = {m.__tablename__: db.scalar(select(func.count()).select_from(m)) for m in TABLES}
    first_day, last_day = db.execute(select(func.min(AccountDaily.date), func.max(AccountDaily.date))).one()
    first_post, last_post = db.execute(select(func.min(OwnVideo.create_time), func.max(OwnVideo.create_time))).one()
    snap = db.scalars(select(AccountSnapshot).order_by(AccountSnapshot.observed_at.desc()).limit(1)).first()
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    days_expected = (last_day - first_day).days + 1 if first_day and last_day else 0
    check("account days contiguous", days_expected == counts["account_daily"],
          f"{counts['account_daily']} rows for {days_expected} calendar days")
    # JSONB stores Python None as JSON null, which IS NOT NULL in SQL: filter in Python.
    act_rows = [a for a in db.scalars(select(AccountDaily.audience_activity)).all() if a]
    check("activity has 24 hours", all(len(a) == 24 for a in act_rows) if act_rows else False,
          f"{len(act_rows)} days with hourly activity")
    neg = db.scalar(select(func.count()).select_from(OwnVideoSnapshot).where(
        (OwnVideoSnapshot.video_views < 0) | (OwnVideoSnapshot.likes < 0)))
    check("no negative metrics", neg == 0, f"{neg} snapshots with negative views/likes")
    weird = db.scalar(select(func.count()).select_from(OwnVideoSnapshot).where(
        OwnVideoSnapshot.likes > OwnVideoSnapshot.video_views * 2 + 50))
    check("likes <= views (sanity)", weird == 0, f"{weird} snapshots with likes far above views")
    rate = db.scalar(select(func.count()).select_from(OwnVideoSnapshot).where(
        (OwnVideoSnapshot.full_video_watched_rate < 0) | (OwnVideoSnapshot.full_video_watched_rate > 1)))
    check("completion rate within 0..1", rate == 0, f"{rate} out-of-range completion rates")
    if snap and snap.videos_count is not None:
        check("all posts collected", counts["own_videos"] >= min(snap.videos_count, 600),
              f"{counts['own_videos']} stored vs {snap.videos_count} reported by TikTok")
    unver = db.scalar(select(func.count()).select_from(Creator).where(Creator.active.is_(True), Creator.handle_status != "verified"))
    check("watchlist handles verified", unver == 0, f"{unver} active handles not yet confirmed")
    timing = intel.posting_times(db, [])
    tz = timing.get("activity_timezone") or {}
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "counts": counts,
        "ranges": {"account_days": [str(first_day) if first_day else None, str(last_day) if last_day else None],
                   "own_posts": [first_post.isoformat() if first_post else None, last_post.isoformat() if last_post else None]},
        "null_rates": {
            "post.views": _null_rate(db, OwnVideoSnapshot, OwnVideoSnapshot.video_views),
            "post.reach": _null_rate(db, OwnVideoSnapshot, OwnVideoSnapshot.reach),
            "post.completion": _null_rate(db, OwnVideoSnapshot, OwnVideoSnapshot.full_video_watched_rate),
            "post.retention": _null_rate(db, OwnVideoSnapshot, OwnVideoSnapshot.retention),
            "post.sources": _null_rate(db, OwnVideoSnapshot, OwnVideoSnapshot.impression_sources),
            "day.views": _null_rate(db, AccountDaily, AccountDaily.video_views),
            "day.activity": (round(1 - len(act_rows) / counts["account_daily"], 3) if counts["account_daily"] else None),
        },
        "account": {"followers": snap.followers_count if snap else None, "videos": snap.videos_count if snap else None,
                    "observed_at": snap.observed_at.isoformat() if snap else None},
        "activity_timezone": {k: tz.get(k) for k in ("used", "basis", "fit_utc", "fit_et", "best_shift_hours", "confidence")},
        "checks": checks,
        "ok": all(c["ok"] for c in checks),
    }
