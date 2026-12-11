"""Daily Content Radar: 5-10 ranked, evidence-backed ideas each morning (7 AM ET).

Opportunity score (spec): 25% trend momentum, 25% comparable-creator breakout, 20% audience relevance,
15% own history, 10% competition, 5% feasibility. Missing components are dropped and the remaining
weights renormalized; confidence reflects how much of the weight was backed by data.
"""
from __future__ import annotations

import datetime as dt
from collections import Counter
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from . import intel, seed
from .db import session_scope
from .models import (
    AccountDaily, CompetitorVideoSnapshot, HashtagSnapshot, OwnVideoSnapshot, RadarIdea, RadarRun, SearchSnapshot,
    SoundSnapshot,
)

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
VERSION = "radar-2"

FEASIBILITY = {"gta": 0.9, "streaming": 0.9, "reactions": 0.9, "talking": 0.8, "rizz": 0.6, "interviews": 0.6,
               "dance": 0.5, "lifestyle": 0.6, "general": 0.6}

HOOKS = {
    "gta": "Open on the wildest 2 seconds of the {kw} moment, then cut to your reaction. Caption the payoff, not the setup.",
    "streaming": "Start mid-chaos on the {kw} clip; on-screen text: what happened next is crazy.",
    "reactions": "Freeze-frame the {kw} moment, your face in the corner, first line: \"Nah because...\"",
    "talking": "First 2 seconds: your one-sentence take on {kw}, said straight to camera. No intro.",
    "rizz": "Cold open on the line that landed (or flopped) about {kw}; reveal the setup after.",
    "interviews": "Lead with the strangest answer you got about {kw}, then rewind to the question.",
    "dance": "Hit the strongest beat of the sound in the first second; full-body framing, no text needed.",
    "lifestyle": "Show the end result first ({kw}), then the 3-step how.",
    "general": "Put the most surprising moment about {kw} in the first 2 seconds.",
}


def _comp(value, weight, label):
    return {"value": None if value is None else round(float(value), 3), "weight": weight,
            "label": label if value is not None else "missing"}


def _score(components: dict) -> tuple[float, str]:
    return intel.weighted({k: (c["value"], c["weight"], c["label"]) for k, c in components.items()})


def build(db) -> dict:
    now = dt.datetime.now(UTC)
    categories = seed.get_setting(db, "categories") or {}
    slots = seed.get_setting(db, "posting_slots_et") or ["16:00", "19:00"]
    feas = {**FEASIBILITY, **(seed.get_setting(db, "feasibility") or {})}

    videos = intel.own_video_table(db)
    perf = intel.category_performance(videos)
    timing = intel.posting_times(db, slots)
    breakouts = intel.creator_breakouts(db)
    kw_scores = intel.keyword_scores(db, [b["caption"] or "" for b in breakouts])
    sounds = intel.sound_climbers(db)
    tags = intel.hashtag_latest(db)

    cands: list[dict] = []

    # 1. search-trend ideas (TikTok trending/related searches)
    for k in kw_scores[:40]:
        cat = k["category"]
        momentum = k["components"]["momentum"]["value"]
        m_label = k["components"]["momentum"]["label"]
        if momentum is None:  # one day of data: use rank-based demand as a weaker proxy
            momentum, m_label = k["components"]["proxy_demand"]["value"] * 0.8, "estimated"
        brk = [b for b in breakouts if intel._norm(k["keyword"]) in intel._norm(b["caption"] or "")]
        own, own_label = intel.own_history_score(cat, perf)
        tag = tags.get(k["keyword"].replace(" ", "").lower())
        comp, comp_label = intel.competition_score(tag["post_count"] if tag else None)
        components = {
            "trend_momentum": _comp(momentum, 0.25, m_label),
            "creator_breakout": _comp(min(1.0, max(b["ratio"] for b in brk) / 5) if brk else None, 0.25, "estimated"),
            "audience_relevance": _comp(k["components"]["relevance"]["value"], 0.20, "estimated"),
            "own_history": _comp(own, 0.15, own_label),
            "competition": _comp(comp, 0.10, comp_label),
            "feasibility": _comp(feas.get(cat, 0.6), 0.05, "hypothesis"),
        }
        ev = [{"text": f"\"{k['keyword']}\" is #{k['best_rank']} in TikTok search suggestions"
                       + (f", seen on {k['days_seen']} days" if k["days_seen"] > 1 else ""),
               "label": "measured", "source": "TikTok discovery_search"}]
        if brk:
            b = brk[0]
            ev.append({"text": f"@{b['handle']} got {b['ratio']}x their usual views with a similar topic",
                       "label": "estimated", "source": "vidIQ profile videos", "ref": b.get("url")})
        if own is not None:
            c = perf["categories"][cat]
            ev.append({"text": f"Your {categories.get(cat, {}).get('label', cat)} posts run at {c['index']}x your median views ({c['n']} posts)",
                       "label": "estimated", "source": "TikTok post analytics"})
        cands.append({"category": cat, "kind": "search_trend", "title": k["keyword"], "keyword": k["keyword"],
                      "components": components, "evidence": ev})

    # 2. sound ideas (Commercial Music Library climbers)
    for s in sounds[:5]:
        if s["momentum"] is None or s["momentum"] <= 0:
            continue
        components = {
            "trend_momentum": _comp(min(1.0, 0.5 + s["momentum"] / 20), 0.25, "measured"),
            "creator_breakout": _comp(None, 0.25, "missing"),
            "audience_relevance": _comp(0.55, 0.20, "hypothesis"),
            "own_history": _comp(intel.own_history_score("dance", perf)[0], 0.15, "estimated"),
            "competition": _comp(None, 0.10, "missing"),
            "feasibility": _comp(feas.get("dance", 0.5), 0.05, "hypothesis"),
        }
        ev = [{"text": f"\"{s['name']}\" by {s['artist']} is #{s['rank']} on TikTok's Commercial Music chart and climbed "
                       f"{s['momentum']:+g} places (3-day average)", "label": "measured", "source": "TikTok CML chart"},
              {"text": "Commercial Music Library tracks are cleared for business use; not every viral sound is on this chart",
               "label": "measured", "source": "TikTok docs"}]
        cands.append({"category": "dance", "kind": "sound", "title": f"{s['name']} - {s['artist']}", "keyword": s["name"],
                      "sound": {"id": s["id"], "name": s["name"], "artist": s["artist"], "rank": s["rank"]},
                      "components": components, "evidence": ev})

    # 3. creator-format ideas (watchlist breakouts)
    for b in breakouts[:6]:
        cat = (b["categories"] or ["streaming"])[0]
        own, own_label = intel.own_history_score(cat, perf)
        components = {
            "trend_momentum": _comp(None, 0.25, "missing"),
            "creator_breakout": _comp(min(1.0, b["ratio"] / 5), 0.25, "estimated"),
            "audience_relevance": _comp(intel.relevance(b["caption"] or cat) or 0.6, 0.20, "estimated"),
            "own_history": _comp(own, 0.15, own_label),
            "competition": _comp(None, 0.10, "missing"),
            "feasibility": _comp(feas.get(cat, 0.6), 0.05, "hypothesis"),
        }
        ev = [{"text": f"@{b['handle']} pulled {b['ratio']}x their median views ({b['views']:,} views)",
               "label": "estimated", "source": "vidIQ profile videos", "ref": b.get("url")}]
        cands.append({"category": cat, "kind": "creator_format", "title": f"@{b['handle']} format: {(b['caption'] or '')[:80]}",
                      "keyword": (b["caption"] or "")[:60], "components": components, "evidence": ev,
                      "ref": b.get("url")})

    # 4. double down on own winners from the last 30 days
    recent = [v for v in videos if v["create_time"] and now - v["create_time"] < dt.timedelta(days=30) and v["views"]]
    if recent and perf["account_median_views"]:
        top = max(recent, key=lambda v: v["views"])
        idx = top["views"] / perf["account_median_views"]
        if idx >= 2:
            cat = (top["categories"] or ["general"])[0]
            components = {
                "trend_momentum": _comp(None, 0.25, "missing"),
                "creator_breakout": _comp(None, 0.25, "missing"),
                "audience_relevance": _comp(0.8, 0.20, "estimated"),
                "own_history": _comp(min(1.0, 0.5 + idx / 10), 0.15, "measured"),
                "competition": _comp(None, 0.10, "missing"),
                "feasibility": _comp(0.9, 0.05, "hypothesis"),
            }
            comp_txt = f", {round(top['completion'] * 100)}% watched to the end" if top["completion"] is not None else ""
            ev = [{"text": f"Your post \"{(top['caption'] or '')[:60]}\" got {top['views']:,} views ({idx:.1f}x your median){comp_txt}",
                   "label": "measured", "source": "TikTok post analytics", "ref": top["share_url"]}]
            cands.append({"category": cat, "kind": "own_winner", "title": f"Part 2: {(top['caption'] or 'your best recent post')[:80]}",
                          "keyword": (top["caption"] or "")[:60], "components": components, "evidence": ev})

    # 5. breakout formats from vidIQ topic research (real comparable videos, small/mid creators first)
    from . import research
    from .models import BreakoutPost
    topic_posts = db.scalars(select(BreakoutPost).where(BreakoutPost.observed_at >= now - dt.timedelta(days=21),
                                                        BreakoutPost.outlier_score >= 3)
                             .order_by(BreakoutPost.outlier_score.desc()).limit(40)).all()
    for bp in topic_posts:
        d = research.breakout_dict(bp)
        cat = bp.query_key if bp.query_key in categories else ((bp.categories or ["general"])[0])
        own, own_label = intel.own_history_score(cat, perf)
        small = d["followers"] is not None and d["followers"] <= 250_000
        components = {
            "trend_momentum": _comp(_recency(bp.posted_at, now), 0.25, "estimated" if bp.posted_at else "missing"),
            "creator_breakout": _comp(min(1.0, (bp.outlier_score or 0) / 10), 0.25, "measured"),
            "audience_relevance": _comp(0.85 if cat in categories else 0.5, 0.20, "estimated"),
            "own_history": _comp(own, 0.15, own_label),
            "competition": _comp(0.7 if small else 0.45 if d["followers"] else None, 0.10, "estimated"),
            "feasibility": _comp(_effort(d["effort"], feas.get(cat, 0.6)), 0.05, "estimated" if d["effort"] else "hypothesis"),
        }
        ev = [{"text": f"@{d['handle']} ({_short(d['followers'])} followers) got {_short(d['views'])} views, "
                       f"{d['outlier_score']:g}x their median", "label": "measured", "source": "vidIQ outlier search",
               "ref": d["url"]}]
        if d["concept"]:
            ev.append({"text": f"What it is: {d['concept']}", "label": "AI-suggested", "source": "vidIQ video analysis"})
        cands.append({"category": cat, "kind": "breakout_format",
                      "title": f"{(d['template'] or d['concept'] or d['caption'] or 'Breakout format')[:90]}",
                      "keyword": (d["template"] or d["caption"] or "")[:60], "components": components, "evidence": ev,
                      "ref": d["url"], "comparables_seed": [d]})

    # attach real comparable videos to every candidate; no comparable => lower confidence
    for c in cands:
        comps = c.pop("comparables_seed", None) or []
        more = research.comparables_for(db, c["category"], f"{c['title']} {c['keyword']}", limit=4)
        seen = {x["video_id"] for x in comps}
        comps += [x for x in more if x["video_id"] not in seen]
        c["comparables"] = comps[:4]
        if c["comparables"] and c["components"]["creator_breakout"]["value"] is None:
            best = max((x["outlier_score"] or 0) for x in c["comparables"])
            c["components"]["creator_breakout"] = _comp(min(1.0, best / 10), 0.25, "measured")
        for x in c["comparables"][:3]:
            if x["url"] and not any(e.get("ref") == x["url"] for e in c["evidence"]):
                c["evidence"].append({"text": f"Comparable: @{x['handle']} {_short(x['views'])} views "
                                              f"({x['outlier_score']:g}x median)" + (f" - {x['concept'][:120]}" if x.get("concept") else ""),
                                      "label": "measured", "source": "vidIQ outlier search", "ref": x["url"],
                                      "kind": "comparable"})

    # score, diversify (max 2 per category), keep 5-10
    for c in cands:
        c["score"], c["confidence"] = _score(c["components"])
        if not c["comparables"] and c["kind"] != "own_winner":
            c["score"] = round(c["score"] * 0.85, 1)
            c["confidence"] = "low"
            c["evidence"].append({"text": "No comparable breakout video found yet for this idea, so it is untested.",
                                  "label": "hypothesis", "source": "JSI"})
    cands.sort(key=lambda c: -c["score"])
    picked, per_cat = [], Counter()
    for c in cands:
        if per_cat[c["category"]] >= 2:
            continue
        if any(intel._norm(c["keyword"]) == intel._norm(p["keyword"]) for p in picked):
            continue
        picked.append(c)
        per_cat[c["category"]] += 1
        if len(picked) >= 10:
            break

    date_et = now.astimezone(ET).date()
    inputs = {
        "own_videos": len(videos), "account_days": db.scalar(select(func.count()).select_from(AccountDaily)),
        "keywords_scored": len(kw_scores), "sounds": len(sounds), "creator_breakouts": len(breakouts),
        "breakout_posts": len(topic_posts),
        "last_search": _iso(db.scalar(select(func.max(SearchSnapshot.observed_at)))),
        "last_sounds": _iso(db.scalar(select(func.max(SoundSnapshot.observed_at)))),
        "last_hashtags": _iso(db.scalar(select(func.max(HashtagSnapshot.observed_at)))),
        "last_posts": _iso(db.scalar(select(func.max(OwnVideoSnapshot.confirmed_until)))),
        "last_creators": _iso(db.scalar(select(func.max(CompetitorVideoSnapshot.observed_at)))),
        "candidates": len(cands),
    }
    run = RadarRun(date_et=date_et, inputs=inputs, timing=_jsonable(timing), algorithm_version=VERSION)
    db.add(run)
    db.flush()
    for i, c in enumerate(picked):
        cat = c["category"]
        seeds = (categories.get(cat) or {}).get("seeds", [])
        label = (categories.get(cat) or {}).get("label", cat.title())
        action = _action(c, label)
        db.add(RadarIdea(
            run_id=run.id, rank=i + 1, category=cat, kind=c["kind"], title=c["title"][:300], action=action,
            hook=_hook(c, cat),
            score=c["score"], confidence=c["confidence"], components=c["components"],
            evidence=_jsonable(c["evidence"] + ([{"kind": "comparables", "items": c["comparables"]}] if c["comparables"] else [])),
            hashtags=intel.hashtag_set(db, cat, seeds + [c["keyword"].replace(" ", "")]),
            keywords=[k["keyword"] for k in kw_scores if k["category"] == cat][:5] or None,
            sound=c.get("sound"), post_time_et=intel.suggested_slot(timing, i),
        ))
    return {"run_id": run.id, "ideas": len(picked), "candidates": len(cands), "date_et": date_et.isoformat()}


def _recency(posted, now) -> float | None:
    if not posted:
        return None
    days = (now - posted).total_seconds() / 86400
    return round(max(0.1, min(1.0, 1 - days / 30)), 3)


def _effort(effort: str | None, default: float) -> float:
    e = (effort or "").lower()
    return 0.95 if "hour" in e else 0.75 if "day" in e else 0.4 if "week" in e else default


def _short(n) -> str:
    if n is None:
        return "?"
    for d, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= d:
            return f"{n / d:.1f}".rstrip("0").rstrip(".") + suf
    return str(n)


def _hook(c: dict, cat: str) -> str:
    """Prefer the opening of a real comparable video (vidIQ's description, AI-suggested); fall back to a
    category template (hypothesis)."""
    for x in c.get("comparables") or []:
        if x.get("hook_visual"):
            parts = [f"Like @{x['handle']}'s {x['outlier_score']:g}x breakout: {x['hook_visual']}"]
            if x.get("hook_text"):
                parts.append(f"On-screen text style: {x['hook_text']}")
            return " ".join(parts)[:600]
    return "Template: " + HOOKS.get(cat, HOOKS["general"]).format(kw=c["keyword"][:60])


def _action(c: dict, label: str) -> str:
    if c["kind"] == "breakout_format":
        x = (c.get("comparables") or [{}])[0]
        return (f"Make your own version of this {label.lower()} format: same structure"
                + (f" ({x.get('template')})" if x.get("template") else "") + ", your content and voice.")
    if c["kind"] == "sound":
        return f"Film a short {label.lower()} clip to \"{c['sound']['name']}\" while it's climbing."
    if c["kind"] == "creator_format":
        return f"Remake this format with your own spin. Keep the structure, change the content."
    if c["kind"] == "own_winner":
        return "Post a follow-up to your recent winner while that audience is still warm."
    return f"Make a {label.lower()} video around \"{c['keyword']}\". Put the phrase in your caption and say it early."


def _iso(v):
    return v.isoformat() if v else None


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_jsonable(v) for v in o]
    if isinstance(o, (dt.datetime, dt.date)):
        return o.isoformat()
    return o


async def build_async() -> dict:
    with session_scope() as db:
        return build(db)
