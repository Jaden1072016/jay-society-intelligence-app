"""vidIQ research: credit pacing, handle verification, watchlist sweeps, topic breakout research,
and on-demand tools (inspiration analyzer, ad-hoc breakout search, creator refresh).

Credit allocation (replaces the old "2 creators per day" rotation):
  * Renewable vidIQ credits expire at `renewableResetsAt`; add-on credits do not. Automatic work only
    ever spends renewable credits and never touches add-ons.
  * A share of the plan (default 30%) is held back for on-demand tools. In the last 2 days of a cycle
    the hold-back is released, because unused renewable credits are lost at reset.
  * The rest is paced evenly over the days left in the cycle. Pacing is recomputed from the live
    balance every day, so a quiet day leaves more for later days (no fixed per-day spend).
  * All calls still pass the hard budget guard (monthly/daily/per-call caps, live balance).
Task priority each day: (1) verify unverified handles (one batched sweep, then 5-credit profile
look-ups only for handles the sweep could not confirm), (2) watchlist breakout sweep (10 handles per
5-credit call, weekly), (3) topic breakout research by category (oldest first, every 3+ days).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import math
import re
from typing import Any

from sqlalchemy import func, select

from . import budget, fit, intel, normalize_vidiq as NV, seed
from .db import session_scope
from .logging_setup import log
from .models import BreakoutPost, CompetitorVideoSnapshot, Creator, InspirationAnalysis, Setting
from .providers.mcp_client import McpProvider, ToolRefused

UTC = dt.timezone.utc
CALL = 5  # credits per outlier search / profile call
WATCH_COST = 10

PLAN_DEFAULTS = {
    "reserve_credits": 20,      # renewable credits kept for on-demand tools (inspiration analyzer, ad-hoc search)
    "release_days": 2,          # release the reserve this many days before reset
    "topic_every_days": 7,      # re-research a category at most this often
    "bootstrap_credits": 30,    # one-time allowance while categories have never been researched
    "sweep_every_days": 14,     # watchlist (big creators) sweep
    "verify_per_day": 1,        # per-handle profile look-ups, after research
    "topic_results": 20,        # results per research call (same price as 5)
    "topic_outlier_min": 3.0,
    "contrast_per_week": 1,     # breakout-vs-ordinary comparisons (5 credits each)
    "influencer_every_days": 7,  # influencer intelligence: one watchlist creator's latest videos (5 credits)
}
# Follower ceilings rotated per category so each tier gets researched: <100K, <25K, <5K.
TIERS = [100_000, 25_000, 5_000]


def now() -> dt.datetime:
    return dt.datetime.now(UTC)


def _settings(db) -> dict:
    return {**PLAN_DEFAULTS, **(seed.get_setting(db, "vidiq_plan") or {})}


def _state(db) -> dict:
    row = db.get(Setting, "vidiq_research_state")
    return dict(row.value) if row else {}


def _save_state(db, st: dict) -> None:
    row = db.get(Setting, "vidiq_research_state")
    if row is None:
        db.add(Setting(key="vidiq_research_state", value=st))
    else:
        row.value = st


def _iso_dt(v) -> dt.datetime | None:
    if not v:
        return None
    if isinstance(v, dt.datetime):
        return v
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=UTC)
    except ValueError:
        return None


def _floor5(x: float) -> int:
    return max(0, int(x // CALL) * CALL)


# ------------------------------------------------------------------------------- the credit plan
def credit_plan(db, at: dt.datetime | None = None) -> dict:
    at = at or now()
    cfg = _settings(db)
    b = budget.summary(db, "vidiq")
    d = b.get("provider_details") or {}
    renewable = d.get("renewableCredits")
    if renewable is None:
        renewable = b.get("provider_balance")
    addon = d.get("addOnCredits") or 0
    plan_size = d.get("maxRenewableCredits") or b["monthly_cap"]
    reset = _iso_dt(d.get("renewableResetsAt")) or _iso_dt(b.get("provider_reset_at"))
    if reset and reset > at:
        days_left = max(1, math.ceil((reset - at).total_seconds() / 86400))
    else:
        nxt = (at.replace(day=1) + dt.timedelta(days=32)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        days_left = max(1, math.ceil((nxt - at).total_seconds() / 86400))
    reserve = int(cfg.get("reserve_credits", 20))
    released = days_left <= cfg["release_days"]
    if released:
        reserve = 0
    if renewable is None:  # balance never read: spend nothing automatically
        pool = 0
    else:
        pool = max(0, int(renewable) - reserve)
    month_left = max(0, b["monthly_cap"] - b["used_this_month"])
    day_left = max(0, b["daily_cap"] - b["used_today"])
    pool = min(pool, max(0, month_left - (0 if released else min(reserve, month_left // 3))))
    pace = pool / days_left
    researched = set((_state(db).get("topics") or {}).keys())
    unresearched = [k for k in seed.categories(db) if k not in researched]
    bootstrap = bool(unresearched)
    target = max(pace, min(float(cfg.get("bootstrap_credits", 30)), CALL * len(unresearched))) if bootstrap else pace
    today_auto = _floor5(min(pool, day_left, target))
    verify_budget = 0  # handle checks now come out of today's allowance, after category research
    on_demand = max(0, min(day_left, month_left, int(renewable or 0) + int(addon)))
    return {
        "renewable": renewable, "addon": addon, "plan_size": plan_size, "resets_at": reset.isoformat() if reset else None,
        "days_left": days_left, "reserve": reserve, "reserve_released": released, "auto_pool": pool,
        "pace_per_day": round(pace, 1), "today_auto": today_auto, "verify_budget": verify_budget,
        "bootstrap": bootstrap, "unresearched_categories": unresearched,
        "on_demand_available": on_demand, "caps": {"monthly": b["monthly_cap"], "daily": b["daily_cap"],
                                                   "used_month": b["used_this_month"], "used_today": b["used_today"]},
        "enabled": b["enabled"],
        "rules": [
            "Add-on credits are never spent automatically.",
            f"{reserve} renewable credits are held for on-demand tools" + (" (released: cycle ends soon)" if released else "."),
            "Daily spend is paced over the days left in the vidIQ cycle and recomputed from the live balance.",
            "Priority: research your categories (small-creator breakouts) first, then the watchlist, then handle checks.",
            "Categories never researched get a one-time catch-up allowance.",
        ],
    }


# ------------------------------------------------------------------------------- storage helpers
def _tier(f: int | None) -> str | None:
    if f is None:
        return None
    return "<5K" if f < 5_000 else "5-25K" if f < 25_000 else "25-100K" if f < 100_000 else "100K-1M" if f < 1_000_000 else "1M+"


def store_breakouts(db, posts: list[dict], query_key: str, source: str, call_id: int | None, at: dt.datetime) -> int:
    n = 0
    cat_cfg = seed.categories(db, include_disabled=True)
    for p in posts:
        if p.get("platform", "tiktok") != "tiktok":
            continue
        cats = [m[0] for m in fit.match_categories(fit.post_text(p), cat_cfg)]
        row = db.scalar(select(BreakoutPost).where(BreakoutPost.video_id == p["video_id"], BreakoutPost.query_key == query_key))
        vals = dict(handle=p["handle"], url=p.get("url"), caption=p.get("caption"), views=p.get("views"),
                    outlier_score=p.get("outlier_score"), creator_median=p.get("creator_median"), followers=p.get("followers"),
                    duration_s=p.get("duration_s"), posted_at=p.get("posted_at"), analysis=p.get("analysis") or None,
                    categories=cats or None, observed_at=at, source_call_id=call_id)
        if row is None:
            db.add(BreakoutPost(video_id=p["video_id"], query_key=query_key, source=source, platform="tiktok",
                                first_seen_at=at, **vals))
            n += 1
        else:
            keep = (row.analysis or {}).get("contrast")
            for k, v in vals.items():
                if v is not None:
                    setattr(row, k, v)
            if keep and isinstance(row.analysis, dict):
                row.analysis = {**row.analysis, "contrast": keep}
        # keep the creator-video history too (views over time, used for medians)
        if not db.scalar(select(CompetitorVideoSnapshot.id).where(CompetitorVideoSnapshot.video_id == p["video_id"],
                                                                  CompetitorVideoSnapshot.observed_at == at)):
            db.add(CompetitorVideoSnapshot(creator_handle=p["handle"], video_id=p["video_id"], observed_at=at,
                                           posted_at=p.get("posted_at"), views=p.get("views"), duration_s=p.get("duration_s"),
                                           caption=p.get("caption"), url=p.get("url"), provider="vidiq", source_call_id=call_id))
    return n


def _out_text(o) -> str:
    return o.result.text or (json.dumps(o.result.data) if o.result.data is not None else "")


# ------------------------------------------------------------------------------- tasks
async def sweep(p: McpProvider, handles: list[str], at: dt.datetime | None = None) -> dict:
    """One outlier call for up to 10 handles. Handles with posts are confirmed; absent handles are
    NOT marked wrong (small accounts may simply have no indexed breakouts)."""
    at = at or now()
    o = await p.call("vidiq_instagram_tiktok_outlier_search",
                     {"creatorHandles": handles[:10], "platforms": ["tiktok"], "sort": "views"})
    posts = NV.parse_outliers(_out_text(o)) if o.result.ok else []
    seen = {x["handle"] for x in posts}
    with session_scope() as db:
        new = store_breakouts(db, posts, "watchlist", "creator", o.call_id, at)
        for c in db.scalars(select(Creator).where(Creator.handle.in_(handles[:10]))):
            c.last_swept_at = at
            if c.handle in seen:
                c.last_collected_at = at
                fol = next((x.get("followers") for x in posts if x["handle"] == c.handle and x.get("followers")), None)
                if fol:
                    c.followers, c.followers_at, c.tier = fol, at, _tier(fol)
                if c.handle_status != "verified":
                    c.handle_status, c.verified, c.verified_at, c.handle_checked_at = "verified", True, at, at
                    c.notes = ((c.notes or "") + f"\n{at:%Y-%m-%d}: confirmed by vidIQ breakout sweep").strip()[-1000:]
    return {"handles": len(handles[:10]), "confirmed": sorted(seen), "posts": len(posts), "new": new, "status": o.result.status}


async def verify_handle(p: McpProvider, handle: str, at: dt.datetime | None = None) -> dict:
    at = at or now()
    o = await p.call("vidiq_tiktok_profile", {"handle": handle})
    txt = _out_text(o)
    prof = NV.parse_profile(txt) if o.result.ok else None
    with session_scope() as db:
        c = db.scalar(select(Creator).where(Creator.handle == handle))
        if c is None:
            return {"handle": handle, "status": "gone"}
        c.handle_checked_at = at
        if prof and prof["handle"] == handle:
            c.handle_status, c.verified, c.verified_at = "verified", True, at
            c.followers, c.followers_at, c.tier = prof.get("followers"), at, _tier(prof.get("followers"))
            c.nickname, c.tiktok_verified = prof.get("nickname"), prof.get("verified")
            return {"handle": handle, "status": "verified", "followers": prof.get("followers")}
        if NV.not_found(txt) or (o.result.ok and not prof):
            alts = [a for a in seed.ALTERNATES.get(handle, []) if not db.scalar(select(Creator.id).where(Creator.handle == a))]
            c.handle_status, c.verified = "not_found", False
            c.notes = ((c.notes or "") + f"\n{at:%Y-%m-%d}: vidIQ could not find @{handle}"
                       + (f"; will try @{alts[0]}" if alts else "; please correct the handle")).strip()[-1000:]
            if alts:
                db.add(Creator(handle=alts[0], label=c.label, role=c.role, source="corrected", categories=c.categories))
                c.active = False
            return {"handle": handle, "status": "not_found", "alternate": alts[0] if alts else None}
        return {"handle": handle, "status": f"unknown ({o.result.status})"}


def topic_query(cat: str, meta: dict, profile: dict) -> tuple[str, str]:
    """Targeted, unambiguous query for one category + that category's own audience (not one audience for all)."""
    q = (meta.get("research_query") or f"{meta.get('label', cat)} short-form videos ({', '.join(meta.get('seeds', [])[:4])})")[:480]
    aud = meta.get("audience") or {}
    ages = aud.get("ages") or profile.get("age_range") or [18, 29]
    gender = aud.get("gender", "mixed")
    interests = ", ".join(aud.get("interests") or profile.get("interests", [])[:4])
    region = "United States/American" if profile.get("country", "US") == "US" else profile.get("country")
    aq = (f"Culture/Region: {region}; Global: false; "
          f"Demographics: Gen Z and young millennials {ages[0]}-{ages[1]}, {gender} audience, into {interests};")[:490]
    return q, aq


async def topic_research(p: McpProvider, cat: str, at: dt.datetime | None = None, *, query_key: str | None = None,
                         query: str | None = None, cfg: dict | None = None, followers_max: int | None = None) -> dict:
    at = at or now()
    with session_scope() as db:
        cats = seed.categories(db, include_disabled=True)
        profile = seed.profile(db)
        cfg = cfg or _settings(db)
        st = _state(db)
    q, aq = topic_query(cat, cats.get(cat, {"label": cat, "seeds": []}), profile)
    if query:
        q = query[:480]
    tier_i = int((st.get("tiers") or {}).get(cat, 0)) % len(TIERS)
    fmax = int(followers_max or TIERS[tier_i])
    args = {"query": q, "audienceQuery": aq, "platforms": ["tiktok"], "resultsPerPlatform": int(cfg.get("topic_results", 20)),
            "followersMax": fmax, "outlierScoreMin": float(cfg["topic_outlier_min"]), "embeddingType": "concept",
            "descriptionLanguage": ["en"]}
    o = await p.call("vidiq_instagram_tiktok_outlier_search", args)
    posts = NV.parse_outliers(_out_text(o)) if o.result.ok else []
    with session_scope() as db:
        new = store_breakouts(db, posts, query_key or cat, "topic" if not query else "adhoc", o.call_id, at)
        if not query:
            st = _state(db)
            st.setdefault("topics", {})[cat] = at.isoformat()
            st.setdefault("tiers", {})[cat] = tier_i + 1
            _save_state(db, st)
    log("research", "topic", category=cat, followers_max=fmax, posts=len(posts), new=new, status=o.result.status)
    return {"category": cat, "followers_max": fmax, "posts": len(posts), "new": new, "status": o.result.status}


async def run_daily(p: McpProvider) -> dict:
    """Spend today's allowance by priority. Every call still goes through the budget guard."""
    at = now()
    with session_scope() as db:
        plan = credit_plan(db, at)
        cfg = _settings(db)
        cats_cfg = seed.categories(db)
        cats = list(cats_cfg.keys())
        st = _state(db)
        unverified = [c.handle for c in db.scalars(select(Creator).where(Creator.active.is_(True),
                                                                         Creator.handle_status == "unverified"))]
        unswept_unverified = [c.handle for c in db.scalars(select(Creator).where(
            Creator.active.is_(True), Creator.handle_status == "unverified", Creator.last_swept_at.is_(None)))]
        influencer_due = [c.handle for c in db.scalars(select(Creator).where(
            Creator.active.is_(True), Creator.handle_status == "verified", Creator.role == "inspiration")
            .order_by(Creator.last_collected_at.asc().nulls_first(), Creator.id))]
    log("research", "credit plan", today_auto=plan["today_auto"], verify_budget=plan["verify_budget"],
        days_left=plan["days_left"], pool=plan["auto_pool"])
    done: list[dict] = []
    spent = 0
    if not plan["enabled"]:
        return {"plan": {k: plan[k] for k in ("today_auto", "verify_budget", "days_left", "auto_pool", "reserve")},
                "done": [], "note": "vidIQ paid calls are disabled in settings"}
    try:
        allowance = plan["today_auto"]
        topics = st.get("topics", {})
        # 0. influencer intelligence first when nothing was studied this week (5 credits): the owner asked for the
        #    selected creators' own content, and one profile pull a week is the cheapest way to keep it current
        last_inf = _iso_dt(st.get("influencer_at"))
        inf_every = dt.timedelta(days=int(cfg.get("influencer_every_days", 7)))
        if influencer_due and allowance >= 2 * CALL and (not last_inf or at - last_inf >= inf_every):
            done.append({"task": "influencer_study", **(await influencer_study(p, influencer_due[0], at))})
            allowance -= CALL
            spent += CALL
            st["influencer_at"] = at.isoformat()
        # 1. category research by the owner's research weights: never-researched categories first (highest weight
        #    first), then whichever category is furthest behind its share of research calls
        order = topic_order(cats_cfg, st)
        for c in order:
            if allowance < CALL:
                break
            last = _iso_dt(topics.get(c))
            if last and at - last < dt.timedelta(days=cfg["topic_every_days"]):
                continue
            done.append({"task": "topic", **(await topic_research(p, c, at, cfg=cfg))})
            with session_scope() as db:
                st2 = _state(db)
                st2.setdefault("topic_calls", {})[c] = int(st2.get("topic_calls", {}).get(c, 0)) + 1
                _save_state(db, st2)
            allowance -= CALL
            spent += CALL
        # 1b. queued inspiration analyses (10 credits each) wait until every category has been researched once
        with session_scope() as db:
            queued = [a.id for a in db.scalars(select(InspirationAnalysis).where(InspirationAnalysis.status == "queued")
                                               .order_by(InspirationAnalysis.id))]
            st_now = _state(db)
        unresearched = [c for c in cats if c not in st_now.get("topics", {})]
        for aid in queued[:1]:
            if unresearched or allowance < WATCH_COST:
                break
            with session_scope() as db:
                db.get(InspirationAnalysis, aid).status = "pending"
            r = await analyze_inspiration(p, aid)
            done.append({"task": "inspiration", **r})
            allowance -= WATCH_COST
            spent += WATCH_COST
        # 2. breakout vs ordinary posts for the strongest small-creator breakout (weekly)
        if allowance >= CALL and _contrasts_this_week(st, at) < int(cfg.get("contrast_per_week", 1)):
            target = _contrast_target(at)
            if target:
                done.append({"task": "contrast", **(await contrast(p, target, at))})
                allowance -= CALL
                spent += CALL
        # 3. influencer intelligence: one watchlist creator's own latest videos (the old creatorHandles sweep
        #    returned no videos for big creators, so it is no longer used for this)
        last_inf = _iso_dt(st.get("influencer_at"))
        if influencer_due and allowance >= CALL and (
                not last_inf or at - last_inf >= dt.timedelta(days=int(cfg.get("influencer_every_days", 7)))):
            done.append({"task": "influencer_study", **(await influencer_study(p, influencer_due[0], at))})
            allowance -= CALL
            spent += CALL
        # 4. handle checks with whatever is left
        if unswept_unverified and allowance >= CALL:
            r = await sweep(p, unswept_unverified[:10], at)
            allowance -= CALL
            spent += CALL
            done.append({"task": "verify_sweep", **r})
            unverified = [h for h in unverified if h not in r["confirmed"]]
        for h in unverified[: cfg["verify_per_day"]]:
            if allowance < CALL:
                break
            done.append({"task": "verify_profile", **(await verify_handle(p, h, at))})
            allowance -= CALL
            spent += CALL
    except ToolRefused as e:
        done.append({"task": "stopped", "reason": str(e)[:200]})
    log("research", "done", spent_estimate=spent, tasks=[d.get("task") for d in done],
        unverified=len(unverified), influencer_queue=len(influencer_due))
    return {"plan": {k: plan[k] for k in ("today_auto", "verify_budget", "days_left", "auto_pool", "reserve")},
            "done": done, "spent_estimate": spent}


def topic_order(cats_cfg: dict, st: dict) -> list[str]:
    """Research order from the owner's weights (research effort, not posting quotas). Categories with weight 0 are
    not researched. Never-researched categories go first, highest weight first; after that, the category with the
    fewest research calls relative to its weight."""
    topics, calls = st.get("topics", {}), st.get("topic_calls", {})
    w = {k: float(c.get("research_weight", 5)) for k, c in cats_cfg.items()}
    live = [k for k in cats_cfg if w[k] > 0]
    def key(c):
        n = int(calls.get(c, 1 if c in topics else 0))
        return (c in topics, n / w[c], -w[c], topics.get(c, ""))
    return sorted(live, key=key)


async def influencer_study(p: McpProvider, handle: str, at: dt.datetime | None = None) -> dict:
    """Influencer intelligence: one watchlist creator's latest ~10 videos (5 credits). Stored as that creator's video
    history; the radar uses it as context (recurring formats, what beat their own median), never as a target."""
    at = at or now()
    o = await p.call("vidiq_tiktok_profile_videos", {"handle": handle})
    vids = NV.profile_video_rows(o.result.data if o.result.data is not None else _out_text(o)) if o.result.ok else []
    from . import influencers
    vids = influencers.own_rows(vids, handle)  # their own posts only
    with session_scope() as db:
        for v in vids:
            if not v.get("video_id"):
                continue
            db.add(CompetitorVideoSnapshot(creator_handle=handle, video_id=str(v["video_id"]), observed_at=at,
                                           posted_at=v.get("posted_at"), views=v.get("views"), likes=v.get("likes"),
                                           comments=v.get("comments"), shares=v.get("shares"), saves=v.get("saves"),
                                           duration_s=v.get("duration_s"), caption=v.get("caption"), url=v.get("url"),
                                           provider="vidiq_profile", source_call_id=o.call_id))
        c = db.scalar(select(Creator).where(Creator.handle == handle))
        if c is not None:
            c.last_swept_at = at
            if vids:
                c.last_collected_at = at
        st = _state(db)
        st["influencer_at"] = at.isoformat()
        _save_state(db, st)
    log("research", "influencer", handle=handle, videos=len(vids), status=o.result.status)
    return {"handle": handle, "videos": len(vids), "status": o.result.status}


# ------------------------------------------------------------------------------- breakout vs ordinary
def _contrasts_this_week(st: dict, at: dt.datetime) -> int:
    return sum(1 for t in st.get("contrasts", []) if (_iso_dt(t) or at) > at - dt.timedelta(days=7))


def _contrast_target(at: dt.datetime) -> int | None:
    """Strongest recent small-creator breakout that fits the brand and has not been compared yet."""
    with session_scope() as db:
        cats, prof = seed.categories(db), seed.profile(db)
        rows = db.scalars(select(BreakoutPost).where(
            BreakoutPost.source == "topic", BreakoutPost.outlier_score >= 5, BreakoutPost.followers <= 100_000,
            BreakoutPost.observed_at >= at - dt.timedelta(days=14)).order_by(BreakoutPost.outlier_score.desc()).limit(40)).all()
        for r in rows:
            if (r.analysis or {}).get("contrast"):
                continue
            if fit.assess_post(breakout_dict_raw(r), cats, prof, prefer=r.query_key)["eligible"]:
                return r.id
    return None


def breakout_dict_raw(r: BreakoutPost) -> dict:
    return {"handle": r.handle, "caption": r.caption, "analysis": r.analysis or {}, "followers": r.followers}


def _caption_feats(c: str | None) -> dict:
    c = c or ""
    words = re.sub(r"[#@]\S+", " ", c).split()
    return {"words": len(words), "hashtags": len(re.findall(r"#\w+", c)), "question": "?" in c,
            "emoji": bool(re.search(r"[\U0001F300-\U0001FAFF]", c))}


def contrast_stats(breakout: dict, videos: list[dict]) -> dict:
    """How one breakout differs from the same creator's ordinary posts (measured from vidIQ's video list)."""
    others = [v for v in videos if v.get("video_id") != breakout.get("video_id") and v.get("views") is not None]
    if len(others) < 3:
        return {"available": False, "reason": f"only {len(others)} other recent posts"}
    import statistics as stx
    med = stx.median(v["views"] for v in others)
    ordinary = [v for v in others if v["views"] <= med * 1.5]
    durs = [v["duration_s"] for v in ordinary if v.get("duration_s")]
    feats = [_caption_feats(v.get("caption")) for v in ordinary]
    b = _caption_feats(breakout.get("caption"))
    out = {
        "available": True, "ordinary_n": len(ordinary), "ordinary_median_views": int(med),
        "breakout_views": breakout.get("views"), "breakout_duration_s": breakout.get("duration_s"),
        "ordinary_median_duration_s": round(stx.median(durs), 1) if durs else None,
        "breakout_caption_words": b["words"], "ordinary_caption_words": round(stx.median(f["words"] for f in feats), 1) if feats else None,
        "breakout_hashtags": b["hashtags"], "ordinary_hashtags": round(stx.median(f["hashtags"] for f in feats), 1) if feats else None,
    }
    notes = []
    if out["breakout_duration_s"] and out["ordinary_median_duration_s"]:
        r = out["breakout_duration_s"] / out["ordinary_median_duration_s"]
        if r <= 0.7:
            notes.append(f"shorter than usual ({out['breakout_duration_s']:g}s vs {out['ordinary_median_duration_s']:g}s typical)")
        elif r >= 1.4:
            notes.append(f"longer than usual ({out['breakout_duration_s']:g}s vs {out['ordinary_median_duration_s']:g}s typical)")
        else:
            notes.append(f"similar length to their usual posts (~{out['ordinary_median_duration_s']:g}s)")
    if out["ordinary_caption_words"] is not None and b["words"] > out["ordinary_caption_words"] + 4:
        notes.append("caption tells the story/payoff in words, unlike their usual posts")
    elif out["ordinary_caption_words"] is not None and b["words"] + 4 < out["ordinary_caption_words"]:
        notes.append("caption is much shorter than usual")
    out["differences"] = notes
    return out


async def contrast(p: McpProvider, breakout_id: int, at: dt.datetime | None = None) -> dict:
    at = at or now()
    with session_scope() as db:
        r = db.get(BreakoutPost, breakout_id)
        handle, bd = r.handle, {"video_id": r.video_id, "views": r.views, "duration_s": r.duration_s, "caption": r.caption}
    o = await p.call("vidiq_tiktok_profile_videos", {"handle": handle})
    vids = NV.profile_video_rows(o.result.data if o.result.data is not None else _out_text(o)) if o.result.ok else []
    stats = contrast_stats(bd, vids) | {"at": at.isoformat(), "call_id": o.call_id}
    with session_scope() as db:
        r = db.get(BreakoutPost, breakout_id)
        r.analysis = {**(r.analysis or {}), "contrast": stats}
        st = _state(db)
        st["contrasts"] = [t for t in st.get("contrasts", []) if (_iso_dt(t) or at) > at - dt.timedelta(days=30)] + [at.isoformat()]
        _save_state(db, st)
    log("research", "contrast", handle=handle, available=stats.get("available"), videos=len(vids))
    return {"handle": handle, "videos": len(vids), "available": stats.get("available"), "status": o.result.status}


# ------------------------------------------------------------------------------- on-demand tools
_TT_URL = re.compile(r"^https://(www\.|m\.|vm\.)?tiktok\.com/[^\s]{3,300}$|^https://(www\.)?instagram\.com/(reel|p)/[A-Za-z0-9_-]{5,40}/?[^\s]{0,100}$|^https://(www\.)?youtube\.com/shorts/[A-Za-z0-9_-]{6,20}[^\s]{0,60}$")


def valid_short_url(url: str) -> bool:
    return bool(_TT_URL.match(url.strip()))


def _job_id(o) -> str | None:
    txt = _out_text(o)
    m = re.search(r"mcpJobId\W+([A-Za-z0-9_-]{6,80})", txt)
    if m:
        return m.group(1)
    d = o.result.data
    if isinstance(d, dict):
        for k in ("mcpJobId", "jobId", "job_id"):
            if d.get(k):
                return str(d[k])
    return None


def _job_done(text: str, data: Any) -> tuple[str, str | None]:
    """-> (status, walkthrough_text). status: completed|failed|running."""
    st = None
    if isinstance(data, dict):
        st = str(data.get("status") or "").lower() or None
    if not st:
        m = re.search(r"\bstatus\W+(completed|complete|succeeded|failed|error|running|pending|queued|processing)\b", text or "", re.I)
        st = m.group(1).lower() if m else None
    if st in ("completed", "complete", "succeeded"):
        body = text
        if isinstance(data, dict):
            for k in ("result", "output", "markdown", "content", "text"):
                if isinstance(data.get(k), str) and len(data[k]) > 40:
                    body = data[k]
                    break
        return "completed", body
    if st in ("failed", "error"):
        return "failed", text
    if st is None and text and len(text) > 400 and "scene" in text.lower():
        return "completed", text
    return "running", None


def extract_walkthrough(text: str) -> dict:
    """Pull a few structured cues out of the walkthrough for the UI (everything here is AI-suggested)."""
    t = text or ""
    hook = None
    m = re.search(r"(?is)(hook|0[:.]00|first (two|three|3|2) seconds?)[^\n]*\n?([^\n]{20,300})", t)
    if m:
        hook = m.group(0).strip()[:300]
    scenes = len(re.findall(r"(?im)^\s*(#+\s*)?(scene|\*\*scene|\d{1,2}:\d{2})", t))
    return {"hook_excerpt": hook, "scene_markers": scenes, "length_chars": len(t), "label": "AI-suggested"}


def comparables_for(db, category: str | None, text: str | None, limit: int = 5) -> list[dict]:
    """Breakout posts most similar to a topic: same category first, then token overlap (Jaccard)."""
    q = set(intel._norm(text or "").split()) - {"the", "a", "and", "to", "of", "in", "on", "with", "for", "is", "my"}
    rows = db.scalars(select(BreakoutPost).where(BreakoutPost.observed_at >= now() - dt.timedelta(days=60))).all()
    scored = []
    for r in rows:
        if r.outlier_score is not None and r.outlier_score < 1.5:
            continue  # a creator's top post that did not beat their median is not evidence of a breakout
        toks = set(intel._norm(" ".join(filter(None, [r.caption, (r.analysis or {}).get("concept")]))).split())
        sim = len(q & toks) / len(q | toks) if q and toks else 0.0
        same = 1.0 if category and (r.query_key == category or category in (r.categories or [])) else 0.0
        score = same * 0.6 + sim * 0.4 + min(0.2, (r.outlier_score or 0) / 100)
        if same or sim > 0.05:
            scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    out, seen = [], set()
    for s, r in scored:
        if r.video_id in seen:
            continue
        seen.add(r.video_id)
        out.append(breakout_dict(r) | {"similarity": round(s, 3)})
        if len(out) >= limit:
            break
    return out


def breakout_dict(r: BreakoutPost) -> dict:
    a = r.analysis or {}
    hook = a.get("hook_0_3s") if isinstance(a.get("hook_0_3s"), dict) else {}
    fmt = a.get("format") if isinstance(a.get("format"), dict) else {}
    eff = a.get("effort") if isinstance(a.get("effort"), dict) else {}
    exe = a.get("execution") if isinstance(a.get("execution"), dict) else {}
    return {"id": r.id, "video_id": r.video_id, "handle": r.handle, "url": r.url, "caption": r.caption, "views": r.views,
            "outlier_score": r.outlier_score, "creator_median": r.creator_median, "followers": r.followers,
            "duration_s": r.duration_s, "posted_at": r.posted_at.isoformat() if r.posted_at else None,
            "concept": a.get("concept"), "hook_visual": hook.get("visual"), "hook_audio": hook.get("audio"),
            "hook_text": hook.get("text"), "template": fmt.get("template"), "style": fmt.get("style"),
            "effort": eff.get("time"), "pacing": exe.get("pacing"), "barrier": eff.get("barrier"), "categories": r.categories, "query_key": r.query_key,
            "source": r.source, "observed_at": r.observed_at.isoformat()}


async def analyze_inspiration(p: McpProvider, analysis_id: int, poll_every: float = 6.0, max_polls: int = 40) -> dict:
    with session_scope() as db:
        a = db.get(InspirationAnalysis, analysis_id)
        url = a.url
    o = await p.call("vidiq_watch_shortform_content", {"url": url})
    job = _job_id(o)
    text, status = None, "failed"
    if o.result.ok and not job:
        status, text = _job_done(_out_text(o), o.result.data)
    elif job:
        for _ in range(max_polls):
            await asyncio.sleep(poll_every)
            q = await p.call("vidiq_job_poll", {"mcpJobId": job}, store_payload=False)
            status, text = _job_done(_out_text(q), q.result.data)
            if status != "running":
                break
    with session_scope() as db:
        a = db.get(InspirationAnalysis, analysis_id)
        a.source_call_id = o.call_id
        if status == "completed" and text:
            a.status, a.text = "ok", text[:60000]
            cat = (intel.categorize(text) or [None])[0]
            a.category = cat
            a.summary = {**extract_walkthrough(text), "comparables": comparables_for(db, cat, text[:2000])}
        else:
            a.status = "failed"
            a.error = (f"provider {o.result.status}; job {status}" if job else f"provider {o.result.status}: {o.result.reason}")[:300]
    if status == "completed" and text:
        from . import ai, ai_tasks
        with session_scope() as db:
            on, _why = ai.available(db)
        if on:
            await ai_tasks.interpret_inspiration(session_scope, analysis_id)
    return {"id": analysis_id, "status": status}


def adhoc_key(query: str) -> str:
    return "adhoc:" + hashlib.sha256(query.strip().lower().encode()).hexdigest()[:12]
