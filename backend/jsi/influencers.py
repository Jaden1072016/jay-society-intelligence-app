"""Influencer Intelligence: what the owner's selected creators publish on their *own* TikTok accounts.

Only rows from the creator's own profile (vidIQ profile videos, provider "vidiq_profile") whose URL is on that
creator's handle count. Clip pages and fan reposts about a creator are culture signals, never influencer data.
Their views are context: a 25M-follower account's numbers are never a target for a small creator.
"""
from __future__ import annotations

import datetime as dt
import re
import statistics
from collections import Counter
from pathlib import Path

from sqlalchemy import select

from . import normalize_vidiq as NV
from .logging_setup import log
from .models import CompetitorVideoSnapshot, Creator

UTC = dt.timezone.utc
DATA = Path(__file__).parent / "data"
# research already paid for before influencer storage existed: (file, handle, observed_at)
SAVED = [("vidiq_profile_kaicenat_2026-12-12.md", "kaicenat", dt.datetime(2026, 12, 12, 8, 50, tzinfo=UTC))]
THEMES = {
    "stream announcement": ("stream", "live", "est", "pm ", "twitch", "kick", "youtube", "tonight", "today at"),
    "collab / event": ("with", "x ", "feat", "collab", "event", "tour"),
    "game": ("gta", "fortnite", "2k", "nba", "minecraft", "game"),
    "music": ("song", "album", "music", "single", "out now"),
}


def url_handle(url: str | None) -> str | None:
    m = re.search(r"tiktok\.com/@([^/?#]+)/", url or "")
    return m.group(1).lower() if m else None


def own_rows(rows: list, handle: str) -> list:
    """Keep only the creator's own posts (URL on their handle)."""
    h = handle.lower()
    return [r for r in rows if (url_handle(getattr(r, "url", None) if not isinstance(r, dict) else r.get("url")) or h) == h]


def import_saved(db) -> int:
    """Store paid-for profile pulls that were made before influencer storage existed (once)."""
    n = 0
    for fname, handle, at in SAVED:
        f = DATA / fname
        if not f.exists():
            continue
        if db.scalar(select(CompetitorVideoSnapshot.id).where(CompetitorVideoSnapshot.creator_handle == handle,
                                                             CompetitorVideoSnapshot.provider == "vidiq_profile")):
            continue
        rows = own_rows(NV.profile_videos_md(f.read_text()), handle)
        for v in rows:
            db.add(CompetitorVideoSnapshot(creator_handle=handle, video_id=str(v["video_id"]), observed_at=at,
                                           posted_at=v.get("posted_at"), views=v.get("views"), likes=v.get("likes"),
                                           comments=v.get("comments"), shares=v.get("shares"), saves=v.get("saves"),
                                           duration_s=v.get("duration_s"), caption=v.get("caption"), url=v.get("url"),
                                           provider="vidiq_profile"))
        c = db.scalar(select(Creator).where(Creator.handle == handle))
        if c is not None and rows:
            c.last_collected_at = max(c.last_collected_at or at, at)
        n += len(rows)
        log("influencers", "imported saved profile pull", handle=handle, videos=len(rows))
    db.flush()
    return n


def latest_rows(db, handles: list[str] | None = None, days: int = 60) -> dict[str, list[CompetitorVideoSnapshot]]:
    q = select(CompetitorVideoSnapshot).where(CompetitorVideoSnapshot.provider == "vidiq_profile",
                                              CompetitorVideoSnapshot.observed_at >= dt.datetime.now(UTC) - dt.timedelta(days=days))
    if handles:
        q = q.where(CompetitorVideoSnapshot.creator_handle.in_(handles))
    latest: dict[tuple, CompetitorVideoSnapshot] = {}
    for r in db.scalars(q):
        k = (r.creator_handle, r.video_id)
        if k not in latest or r.observed_at > latest[k].observed_at:
            latest[k] = r
    out: dict[str, list] = {}
    for (h, _), r in latest.items():
        out.setdefault(h, []).append(r)
    return {h: own_rows(rs, h) for h, rs in out.items()}


def _theme(caption: str | None) -> str:
    t = f" {(caption or '').lower()} "
    for k, words in THEMES.items():
        if any(w in t for w in words):
            return k
    return "other"


def profile(handle: str, rows: list) -> dict:
    """What this creator actually posts (measured from their own profile), as plain facts."""
    vids = sorted(rows, key=lambda r: r.posted_at or dt.datetime.min.replace(tzinfo=UTC), reverse=True)
    views = [r.views for r in vids if r.views]
    med = statistics.median(views) if views else None
    photos = sum(1 for r in vids if "/photo/" in (r.url or ""))
    durs = [r.duration_s for r in vids if r.duration_s and "/photo/" not in (r.url or "")]
    posted = [r.posted_at for r in vids if r.posted_at]
    gaps = [(a - b).days for a, b in zip(posted, posted[1:])]
    themes = Counter(_theme(r.caption) for r in vids)
    top = sorted(vids, key=lambda r: -(r.views or 0))[:3]
    facts = [f"{len(vids)} recent posts on their own account ({photos} photo posts, {len(vids) - photos} videos)."]
    if med:
        facts.append(f"Median {med:,.0f} views per post.")
    if durs:
        facts.append(f"Videos run {int(min(durs))}-{int(max(durs))}s (median {int(statistics.median(durs))}s).")
    if gaps:
        facts.append(f"Posts about every {statistics.median(gaps):g} day(s).")
    main, n = themes.most_common(1)[0] if themes else ("other", 0)
    if main != "other" and n >= 2:
        facts.append(f"Most common post type: {main} ({n} of {len(vids)}).")
    return {
        "handle": handle, "videos": len(vids), "photo_posts": photos, "median_views": med,
        "observed_at": max((r.observed_at for r in vids), default=None),
        "themes": dict(themes), "facts": facts, "label": "measured",
        "top": [{"url": r.url, "views": r.views, "caption": (r.caption or "")[:140], "duration_s": r.duration_s,
                 "vs_median": round(r.views / med, 2) if med and r.views else None,
                 "posted_at": r.posted_at.isoformat() if r.posted_at else None} for r in top],
        "takeaway": ("Their own TikTok is mostly announcements for the stream; the moments people share come from "
                     "clip pages. For you: your TikTok can carry the original moments yourself instead of waiting "
                     "for clippers.") if main == "stream announcement" and n * 2 >= len(vids) else None,
    }


def all_profiles(db) -> list[dict]:
    labels = {c.handle: (c.label or c.handle) for c in db.scalars(select(Creator))}
    return [{**profile(h, rs), "label_name": labels.get(h, h)} for h, rs in sorted(latest_rows(db).items())]
