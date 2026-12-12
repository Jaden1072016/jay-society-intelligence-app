"""The creator brief: one compact, stable block of context every AI task starts from.

It is the first block of every system prompt and is marked for prompt caching, so the day's calls pay for it
once (cache reads cost a tenth). It contains only owner-defined settings and measured data the app already has:
ideal viewer profile, brand preferences, categories and research weights, watchlist, the owner's own post
history (views index vs the 10 posts before), lab verdicts, feedback and the latest taste memo.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from zoneinfo import ZoneInfo

from sqlalchemy import desc, select

from . import feedback, lab, seed
from .models import AccountSnapshot, AIInsight, Creator, Experiment

ET = ZoneInfo("America/New_York")
MAX_CHARS = 18000  # ~5K tokens


def _posts(db) -> list[dict]:
    rows = lab.indexed_videos(db)
    rows.sort(key=lambda v: v["create_time"], reverse=True)
    out = []
    for v in rows[:25]:
        out.append({"id": v["item_id"], "date": v["create_time"].astimezone(ET).strftime("%Y-%m-%d %H:00 ET"),
                    "seconds": v.get("duration"), "views": v["views"], "x_usual": v["views_index"],
                    "finish_rate": v.get("completion"), "category": (v.get("categories") or [None])[0],
                    "caption": (v.get("caption") or "")[:90]})
    return out


def latest_insight(db, kind: str) -> dict | None:
    r = db.scalar(select(AIInsight).where(AIInsight.kind == kind).order_by(desc(AIInsight.created_at)).limit(1))
    return r.data if r else None


def brief(db) -> dict:
    prof = seed.profile(db)
    cats = seed.categories(db)
    acct = db.scalar(select(AccountSnapshot).order_by(desc(AccountSnapshot.observed_at)).limit(1))
    exps = db.scalars(select(Experiment).where(Experiment.status.in_(("running", "concluded")))).all()
    fb = feedback.summary(db)
    out = {
        "creator": {"handle": "@thejaysociety", "followers": getattr(acct, "followers_count", None),
                    "brand": prof.get("brand"), "growth_goal": prof.get("growth_goal")},
        "ideal_viewer": {k: prof.get(k) for k in ("country", "language", "age_range", "interests", "viewer_basis")},
        "brand_preferences": {"content_preferences": prof.get("content_preferences"),
                              "off_brand_topics": prof.get("exclude_terms"),
                              "handle_with_care": prof.get("sensitive_terms"),
                              "famous_creators_audience_follows": prof.get("known_creators")},
        "categories": {k: {"label": c.get("label", k), "research_weight": c.get("research_weight"),
                           "audience": c.get("audience")} for k, c in cats.items()},
        "watchlist": [{"handle": c.handle, "name": c.label, "role": c.role}
                      for c in db.scalars(select(Creator).where(Creator.active.is_(True)))][:20],
        "own_recent_posts": _posts(db),
        "lab": [{"test": e.title, "verdict": (e.result or {}).get("verdict")} for e in exps],
        "feedback": {"summary": {k: fb[k] for k in ("votes", "by_kind", "by_source")},
                     "recent": feedback.for_ai(db, limit=15), "already_done": fb["already_done"][:20]},
        "taste_memo": latest_insight(db, "taste"),
    }
    while len(json.dumps(out, default=str)) > MAX_CHARS and out["own_recent_posts"]:
        out["own_recent_posts"] = out["own_recent_posts"][:-3]
    return out


def brief_text(db) -> str:
    return ("CREATOR BRIEF (owner settings and measured data; use it, never contradict it, never invent numbers):\n"
            + json.dumps(brief(db), ensure_ascii=False, separators=(",", ":"), default=str))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
