"""Read-only audit of cached vidIQ research (no provider calls, no credits): queries, category breakdown,
top breakouts with fit scores, rejections, and the ideas built from them. Logged for owner review."""
from __future__ import annotations

import datetime as dt
from collections import Counter

from sqlalchemy import desc, select

from . import fit, research, seed
from .logging_setup import log
from .models import BreakoutPost, ProviderCall, RadarIdea, RadarRun

OUTLIER_TOOL = "vidiq_instagram_tiktok_outlier_search"


def run(db, days: int = 30, top: int = 15, export: bool = False) -> dict:
    now = dt.datetime.now(dt.timezone.utc)
    cats, prof = seed.categories(db), seed.profile(db)

    calls = db.scalars(select(ProviderCall).where(ProviderCall.tool == OUTLIER_TOOL,
                                                  ProviderCall.started_at >= now - dt.timedelta(days=days))
                       .order_by(ProviderCall.started_at)).all()
    for c in calls:
        log("research_audit", "query", call_id=c.id, at=c.started_at.isoformat(), status=c.status,
            credits=c.credits_used, params=c.params)

    rows = db.scalars(select(BreakoutPost).where(BreakoutPost.observed_at >= now - dt.timedelta(days=days))
                      .order_by(desc(BreakoutPost.outlier_score))).all()
    by_query, by_cat, tiers, assessed, seen = Counter(), Counter(), Counter(), [], set()
    for bp in rows:
        a = fit.assess_post(research.breakout_dict_raw(bp), cats, prof, prefer=bp.query_key if bp.query_key in cats else None)
        dup = bp.video_id in seen
        seen.add(bp.video_id)
        by_query[bp.query_key] += 1
        if a["eligible"] and not dup:
            by_cat[a["category"]] += 1
        f = bp.followers
        tiers["<5K" if f is not None and f < 5000 else "5-25K" if f is not None and f < 25000 else
              "25-100K" if f is not None and f < 100000 else "100K+" if f is not None else "unknown"] += 1
        assessed.append((bp, a, dup))

    log("research_audit", "breakdown", stored=len(rows), by_search=dict(by_query), eligible_by_category=dict(by_cat),
        follower_tiers=dict(tiers), duplicates=sum(1 for *_x, d in assessed if d))

    def row(bp, a):
        an = bp.analysis or {}
        return {"handle": bp.handle, "followers": bp.followers, "url": bp.url, "views": bp.views,
                "median": bp.creator_median, "outlier": bp.outlier_score, "posted": bp.posted_at.isoformat() if bp.posted_at else None,
                "search": bp.query_key, "category": a["category"], "all_matches": a["categories"],
                "brand_fit": a["brand_fit"], "viewer_fit": a["viewer_fit"], "eligible": a["eligible"],
                "blocked": a["blocked"], "blocked_term": a["blocked_term"], "why": a["why"],
                "caption": (bp.caption or "")[:160], "concept": (an.get("concept") or "")[:220],
                "audience": an.get("audience")}

    for i, (bp, a, _d) in enumerate([x for x in assessed if not x[2]][:top], 1):
        log("research_audit", "top video", rank=i, **row(bp, a))
    for bp, a, dup in assessed:
        if dup or not a["eligible"]:
            log("research_audit", "not used", reason="duplicate of a video from another search" if dup else
                (a["blocked"] or ("no category match" if not a["category"] else "viewer mismatch")), **row(bp, a))
        elif bp.posted_at and now - bp.posted_at > dt.timedelta(days=45):
            log("research_audit", "not used", reason="older than 45 days", **row(bp, a))

    # V4: which engine each video feeds (original creator evidence / culture & trend / uncertain / influencer)
    from . import radar
    g = radar.gather(db, now)
    eng = Counter()
    for p in sorted(g["pool"], key=lambda p: (p["c"]["engine"], -(p["d"]["outlier_score"] or 0))):
        eng[(p["c"]["engine"], p["c"]["type"])] += 1
        log("research_audit", "classified", engine=p["c"]["engine"], type=p["c"]["type"], handle=p["d"]["handle"],
            followers=p["d"]["followers"], outlier=p["d"]["outlier_score"], views=p["d"]["views"], url=p["d"]["url"],
            category=p["cat"], search=p["search"], eligible=p["eligible"], reason=p.get("reason"),
            signals=p["c"]["signals"], famous=p["c"]["famous"], concept=(p["d"].get("concept") or "")[:160])
    log("research_audit", "engines", counts={f"{e}/{t}": n for (e, t), n in sorted(eng.items())},
        original_creators=sorted({p["d"]["handle"] for p in g["pool"] if p["c"]["engine"] == "original" and p["eligible"]}))

    # full export (public research data only) so classification can be reviewed and reproduced offline
    for bp in (rows if export else []):
        log("research_audit", "raw breakout", video_id=bp.video_id, handle=bp.handle, search=bp.query_key, source=bp.source,
            url=bp.url, caption=bp.caption, views=bp.views, outlier=bp.outlier_score, median=bp.creator_median,
            followers=bp.followers, duration_s=bp.duration_s, posted=bp.posted_at.isoformat() if bp.posted_at else None,
            observed=bp.observed_at.isoformat(), analysis=bp.analysis)
    from .models import CompetitorVideoSnapshot
    comp = db.scalars(select(CompetitorVideoSnapshot).where(CompetitorVideoSnapshot.observed_at >= now - dt.timedelta(days=days))
                      .order_by(CompetitorVideoSnapshot.creator_handle, desc(CompetitorVideoSnapshot.views))).all()
    watch = set(g["watch"])
    for c in comp:
        if c.creator_handle not in watch and not export:
            continue
        log("research_audit", "raw influencer", handle=c.creator_handle, video_id=c.video_id, url=c.url, caption=c.caption,
            views=c.views, likes=c.likes, comments=c.comments, shares=c.shares, duration_s=c.duration_s,
            posted=c.posted_at.isoformat() if c.posted_at else None)

    rr = db.scalars(select(RadarRun).order_by(desc(RadarRun.id)).limit(1)).first()
    ideas = db.scalars(select(RadarIdea).where(RadarIdea.run_id == rr.id).order_by(RadarIdea.rank)).all() if rr else []
    if rr is not None:
        for h in (rr.inputs or {}).get("held_back", []):
            log("research_audit", "held back", run_id=rr.id, **h)
        prev = db.scalars(select(RadarRun).where(RadarRun.algorithm_version != rr.algorithm_version)
                          .order_by(desc(RadarRun.id)).limit(1)).first()
        if prev is not None:
            old = db.scalars(select(RadarIdea).where(RadarIdea.run_id == prev.id).order_by(RadarIdea.rank)).all()
            log("research_audit", "old vs new", old_version=prev.algorithm_version, new_version=rr.algorithm_version,
                old=[{"rank": o.rank, "category": o.category, "title": o.title, "score": o.score,
                      "inspiration": [x.get("handle") for x in ((o.details or {}).get("inspiration") or [])]} for o in old],
                new=[{"rank": n.rank, "category": n.category, "title": n.title, "score": n.score} for n in ideas])
    for it in ideas:
        d = it.details or {}
        log("research_audit", "idea", run_id=rr.id, rank=it.rank, category=it.category, title=it.title, score=it.score,
            confidence=it.confidence, evidence=it.evidence_level, why_fit=d.get("why_fit"), hook=it.hook,
            action=it.action, record=d.get("record"), steps=d.get("instructions"), entertainment=d.get("entertainment"),
            why_return=d.get("why_return"), trend=d.get("trend_evidence"), influencer=d.get("influencer_patterns"),
            seo_removed=d.get("seo_removed"), components=it.components,
            duration=d.get("duration"), caption=d.get("caption"), hashtags=it.hashtags,
            keywords=it.keywords, sound=it.sound, post_time_et=it.post_time_et, opportunity=d.get("opportunity"),
            inspiration=[{k: x.get(k) for k in ("handle", "followers", "views", "outlier_score", "creator_median", "url",
                                                 "posted_at", "concept", "type")}
                         for x in (d.get("inspiration") or [])])
    return {"queries": len(calls), "stored": len(rows), "ideas": len(ideas)}
