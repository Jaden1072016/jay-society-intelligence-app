"""Owner feedback on recommendations, and what the radar learns from it.

Every effect is small, explainable and shown on the idea ("feedback_applied"). Nothing is learned from a single
click forever: votes older than DECAY_DAYS are ignored, and the owner can undo any vote.
"""
from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict

from sqlalchemy import select

from .models import IdeaFeedback, RadarIdea

UTC = dt.timezone.utc
KINDS = {
    "would_record": "I would record this",
    "not_my_style": "Not my style",
    "wrong_audience": "Wrong audience",
    "too_generic": "Too generic",
    "already_done": "Already done this",
    "save_for_later": "Save for later",
}
DECAY_DAYS = 90
ALREADY_DONE_DAYS = 60
# score points per vote (capped), applied to the format (archetype) the vote was about
FORMAT_POINTS = {"would_record": 3.0, "not_my_style": -8.0, "too_generic": -5.0, "wrong_audience": -4.0}
FORMAT_CAP = (-20.0, 6.0)
CATEGORY_POINTS = {"would_record": 1.0, "not_my_style": -2.0, "wrong_audience": -3.0}
CATEGORY_CAP = (-8.0, 3.0)


def snapshot(i: RadarIdea) -> dict:
    d = i.details or {}
    return {"title": i.title, "record": d.get("record") or i.action, "hook": i.hook, "caption": d.get("caption"),
            "category": i.category, "format": d.get("format"), "variant": d.get("variant"),
            "target": d.get("target"), "score": i.score, "run_id": i.run_id, "source": d.get("source") or "library",
            "inspiration": [p.get("url") for p in (d.get("inspiration") or [])][:5]}


def record(db, idea: RadarIdea, kind: str, note: str | None = None) -> IdeaFeedback:
    if kind not in KINDS:
        raise ValueError("unknown feedback")
    d = idea.details or {}
    fb = IdeaFeedback(idea_id=idea.id, kind=kind, category=idea.category, format_key=d.get("format"),
                      title=idea.title[:300], note=(note or "")[:1000] or None, snapshot=snapshot(idea), active=True)
    db.add(fb)
    if kind == "save_for_later":
        idea.status = "saved"
    elif kind in ("not_my_style", "wrong_audience", "too_generic", "already_done"):
        idea.status = "dismissed"
    db.flush()
    return fb


def active_rows(db, now: dt.datetime | None = None) -> list[IdeaFeedback]:
    now = now or dt.datetime.now(UTC)
    return list(db.scalars(select(IdeaFeedback).where(IdeaFeedback.active.is_(True),
                                                      IdeaFeedback.created_at >= now - dt.timedelta(days=DECAY_DAYS))))


def effects(rows: list, now: dt.datetime | None = None) -> dict:
    """rows: IdeaFeedback-like objects (kind, category, format_key, title, created_at). Pure."""
    now = now or dt.datetime.now(UTC)
    fmt: dict[tuple, float] = defaultdict(float)
    cat: dict[str, float] = defaultdict(float)
    votes: dict[tuple, Counter] = defaultdict(Counter)
    done_titles, done_formats = set(), set()
    for r in rows:
        created = r.created_at if r.created_at and r.created_at.tzinfo else (r.created_at or now).replace(tzinfo=UTC)
        if now - created > dt.timedelta(days=DECAY_DAYS):
            continue
        key = (r.category, r.format_key)
        votes[key][r.kind] += 1
        fmt[key] += FORMAT_POINTS.get(r.kind, 0.0)
        if r.category:
            cat[r.category] += CATEGORY_POINTS.get(r.kind, 0.0)
        if r.kind == "already_done" and now - created <= dt.timedelta(days=ALREADY_DONE_DAYS):
            if r.title:
                done_titles.add(r.title.strip().lower())
            done_formats.add(key)
    fmt = {k: max(FORMAT_CAP[0], min(FORMAT_CAP[1], v)) for k, v in fmt.items()}
    cat = {k: max(CATEGORY_CAP[0], min(CATEGORY_CAP[1], v)) for k, v in cat.items()}
    return {"format": fmt, "category": cat, "votes": {f"{k[0]}/{k[1]}": dict(v) for k, v in votes.items()},
            "done_titles": done_titles, "done_formats": done_formats,
            "too_generic": {k for k, v in votes.items() if v.get("too_generic")},
            "wrong_audience": {k for k, v in votes.items() if v.get("wrong_audience")}}


def adjust(score: float, cat: str, fmt_key: str, eff: dict) -> tuple[float, list[str]]:
    """Score change for one candidate, with the reasons shown to the owner."""
    notes, delta = [], 0.0
    f = eff["format"].get((cat, fmt_key), 0.0)
    c = eff["category"].get(cat, 0.0)
    if f:
        delta += f
        v = eff["votes"].get(f"{cat}/{fmt_key}", {})
        notes.append(f"{'+' if f > 0 else ''}{f:g} from your feedback on this format ("
                     + ", ".join(f"{n}x {KINDS[k].lower()}" for k, n in v.items() if k in FORMAT_POINTS) + ")")
    if c:
        delta += c
        notes.append(f"{'+' if c > 0 else ''}{c:g} from your feedback on this category")
    return round(score + delta, 1), notes


def summary(db) -> dict:
    rows = active_rows(db)
    eff = effects(rows)
    by_source: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        by_source[(r.snapshot or {}).get("source") or "library"][r.kind] += 1
    rates = {src: {"votes": sum(c.values()), "would_record": c.get("would_record", 0),
                   "rate": round(c.get("would_record", 0) / sum(c.values()), 2) if sum(c.values()) else None}
             for src, c in by_source.items()}
    return {"votes": len(rows), "by_kind": dict(Counter(r.kind for r in rows)), "by_source": rates,
            "formats": {f"{k[0]}/{k[1]}": v for k, v in eff["format"].items()},
            "categories": eff["category"], "already_done": sorted(eff["done_titles"])}


def for_ai(db, limit: int = 30) -> list[dict]:
    """Recent feedback as plain facts for the AI layer's prompt."""
    return [{"verdict": KINDS[r.kind], "title": r.title, "category": r.category, "note": r.note}
            for r in sorted(active_rows(db), key=lambda r: r.created_at, reverse=True)[:limit]]
