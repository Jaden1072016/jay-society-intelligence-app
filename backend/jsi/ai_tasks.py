"""AI tasks across the app. Every task follows the same hybrid rule:

  the AI interprets (reads humor, culture, intent, quality; writes concepts and plain-language readings);
  deterministic code decides (scores, statistics, verdicts, caps) and validates every AI answer against stored
  data before it is saved. An answer that cites things that do not exist, or contradicts a measured result, is
  dropped or corrected, and the reason is kept.

All calls go through ai.call_json (creator brief as cached context, token limits, answer cache, dollar budget).
Nothing here runs unless the AI layer is on (API key + ai_engine.enabled).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import subprocess
from collections import Counter

from sqlalchemy import desc, select

from . import ai, seed
from .logging_setup import log
from .models import AIInsight, BreakoutPost, ContentPackage, Experiment, IdeaFeedback, InspirationAnalysis, MediaAsset, \
    RadarIdea

UTC = dt.timezone.utc
NEGATIVE = ("not_my_style", "too_generic", "wrong_audience")


def _h(o) -> str:
    return hashlib.sha256(json.dumps(o, sort_keys=True, default=str).encode()).hexdigest()


def _save_insight(db_factory, kind: str, data: dict, inputs_hash: str | None, usd: float) -> None:
    with db_factory() as db:
        db.add(AIInsight(kind=kind, data=data, inputs_hash=inputs_hash, usd=usd or 0.0))


def _last_insight(db, kind: str) -> AIInsight | None:
    return db.scalar(select(AIInsight).where(AIInsight.kind == kind).order_by(desc(AIInsight.created_at)).limit(1))


# ------------------------------------------------------------------------------- 1. research reads
async def classify_research(db_factory, limit: int = 60, batch: int = 20) -> dict:
    """AI read of new research videos: originality type, humor, comedic mechanism, cultural context, viewer fit,
    SEO terms. Stored on the video; radar.classify merges it with the rules (see classify.merge_ai)."""
    from . import research
    now = dt.datetime.now(UTC)
    with db_factory() as db:
        rows = db.scalars(select(BreakoutPost).where(BreakoutPost.ai.is_(None),
                                                     BreakoutPost.observed_at >= now - dt.timedelta(days=45))
                          .order_by(desc(BreakoutPost.outlier_score))).all()
        seen, todo = set(), []
        for r in rows:
            if r.video_id not in seen:
                seen.add(r.video_id)
                todo.append((r.video_id, research.breakout_dict(r)))
        todo = todo[:limit]
    done, usd, errors = 0, 0.0, []
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        vids = [ai.video_brief(j, {"d": d}) for j, (_vid, d) in enumerate(chunk)]
        r = await ai.call_json(db_factory, "classify", ai.CLASSIFY_SYSTEM, {"videos": vids}, ai.CLASSIFY_SCHEMA)
        usd += r.get("usd") or 0.0
        if not r["ok"]:
            errors.append(r["error"])
            break
        by_id = {v["id"]: v for v in r["data"].get("videos") or [] if isinstance(v.get("id"), int)}
        with db_factory() as db:
            for j, (vid, _d) in enumerate(chunk):
                v = by_id.get(j)
                if not v:
                    continue
                read = {"type": v["type"], "humor": v["humor"][:80], "mechanism": v["mechanism"][:240],
                        "context": v["context"][:240], "viewer_fit": max(0.0, min(1.0, float(v["viewer_fit"]))),
                        "viewer_reason": v["viewer_reason"][:240], "confidence": v["confidence"],
                        "seo_terms": [t[:40] for t in (v.get("seo_terms") or [])[:5] if isinstance(t, str)],
                        "model": ai.config(db)["model"], "at": now.isoformat()}
                for bp in db.scalars(select(BreakoutPost).where(BreakoutPost.video_id == vid)):
                    bp.ai = read
                done += 1
    log("ai", "research reads", videos=done, usd=round(usd, 5), errors=errors[:1])
    return {"videos": done, "usd": round(usd, 5), "errors": errors}


# ------------------------------------------------------------------------------- 2. compare -> validated
def quality(db) -> dict:
    """Owner feedback on AI concepts vs library ideas (deterministic). The AI earns every slot only when its ideas
    are wanted at least as often and rejected no more often, on enough votes from both sources."""
    rows = db.scalars(select(IdeaFeedback).where(IdeaFeedback.active.is_(True))).all()
    by: dict[str, Counter] = {"ai": Counter(), "library": Counter()}
    for r in rows:
        src = (r.snapshot or {}).get("source") or "library"
        by.setdefault(src, Counter())[r.kind] += 1
    out = {}
    for src, c in by.items():
        n = sum(c.values())
        out[src] = {"votes": n, "would_record": round(c["would_record"] / n, 2) if n else None,
                    "negative": round(sum(c[k] for k in NEGATIVE) / n, 2) if n else None}
    a, lib = out["ai"], out["library"]
    min_votes = 8
    validated = (a["votes"] >= min_votes and lib["votes"] >= min_votes and a["would_record"] >= lib["would_record"] - 0.05
                 and a["negative"] <= lib["negative"] + 0.05)
    need = []
    if a["votes"] < min_votes:
        need.append(f"{min_votes - a['votes']} more votes on AI ideas")
    if lib["votes"] < min_votes:
        need.append(f"{min_votes - lib['votes']} more votes on library ideas")
    return {"sources": out, "validated": validated, "min_votes": min_votes, "needs": need,
            "rule": "AI ideas must be marked 'I would record this' at least as often (within 5 points) and rejected "
                    "no more often than library ideas, with 8+ votes on each."}


def mode(db) -> dict:
    cfg = ai.config(db)
    setting = cfg.get("mode", "auto")
    q = quality(db)
    effective = setting if setting in ("compare", "full") else ("full" if q["validated"] else "compare")
    return {"setting": setting, "effective": effective, "quality": q,
            "compare_ai_slots": int(cfg.get("compare_ai_slots", 2))}


# ------------------------------------------------------------------------------- 3. every idea gets an AI read
ENRICH_SYSTEM = """For each of today's video ideas for this creator, add what only a person who gets the culture
would see. Use the creator brief (ideal viewer, brand, his past results, his feedback).
- angle: how HE should play it, in one or two sentences, specific to his personality and audience.
- cultural_context: what the viewer must already know (who/what it references), or "none".
- humor_mechanism: why this is funny or gripping, in one sentence.
- viewer_note: why the ideal viewer would stop scrolling, or a warning if they would not.
- caption_options: two short captions in his voice (casual, lowercase fine, max two emojis, no hashtags, put the main
  search phrase early).
- remove_hashtags / remove_keywords: only items from the idea's own lists that do not describe this exact video, with
  a short reason. Never add new ones.
- sensitivity: anything that could land badly (race, tragedy, minors, harassment), or "none".
Do not change titles, scores or numbers."""

ENRICH_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["ideas"], "properties": {"ideas": {
    "type": "array", "items": {"type": "object", "additionalProperties": False,
                               "required": ["id", "angle", "cultural_context", "humor_mechanism", "viewer_note",
                                            "caption_options", "remove_hashtags", "remove_keywords", "sensitivity"],
                               "properties": {
                                   "id": {"type": "integer"}, "angle": {"type": "string"},
                                   "cultural_context": {"type": "string"}, "humor_mechanism": {"type": "string"},
                                   "viewer_note": {"type": "string"},
                                   "caption_options": {"type": "array", "items": {"type": "string"}},
                                   "remove_hashtags": {"type": "array", "items": {
                                       "type": "object", "additionalProperties": False, "required": ["tag", "why"],
                                       "properties": {"tag": {"type": "string"}, "why": {"type": "string"}}}},
                                   "remove_keywords": {"type": "array", "items": {
                                       "type": "object", "additionalProperties": False, "required": ["keyword", "why"],
                                       "properties": {"keyword": {"type": "string"}, "why": {"type": "string"}}}},
                                   "sensitivity": {"type": "string"}}}}}}


async def enrich_run(db_factory, run_id: int, effective_mode: str) -> dict:
    from .studio import humanizer
    with db_factory() as db:
        ideas = db.scalars(select(RadarIdea).where(RadarIdea.run_id == run_id).order_by(RadarIdea.rank)).all()
        payload = {"ideas": [{
            "id": i.id, "title": i.title, "category": i.category, "source": (i.details or {}).get("source") or "library",
            "record": i.action, "hook": i.hook, "scenes": (i.details or {}).get("beats") or (i.details or {}).get("steps"),
            "caption": (i.details or {}).get("caption"), "hashtags": [h.get("tag") for h in i.hashtags or []],
            "keywords": i.keywords or [], "target": {k: ((i.details or {}).get("target") or {}).get(k)
                                                     for k in ("caption", "kind", "url")} if (i.details or {}).get("target") else None,
            "proof_reads": [p.get("ai") for p in (i.details or {}).get("inspiration") or [] if p.get("ai")][:3]}
            for i in ideas]}
    if not payload["ideas"]:
        return {"ideas": 0}
    r = await ai.call_json(db_factory, "enrich", ENRICH_SYSTEM, payload, ENRICH_SCHEMA)
    if not r["ok"]:
        return {"ideas": 0, "error": r["error"], "usd": r.get("usd")}
    by_id = {x["id"]: x for x in r["data"].get("ideas") or []}
    applied = effective_mode == "full"
    n = 0
    with db_factory() as db:
        for i in db.scalars(select(RadarIdea).where(RadarIdea.run_id == run_id)):
            x = by_id.get(i.id)
            if not x:
                continue
            tags = {(h.get("tag") or "").lower(): h for h in i.hashtags or []}
            rm_t = [t for t in x["remove_hashtags"] if t["tag"].lower() in tags and t["tag"].lower() != "#jaysociety"]
            rm_k = [k for k in x["remove_keywords"] if k["keyword"] in (i.keywords or [])]
            caps = [humanizer.rules(c, keep_hashtags=False)["text"][:150] for c in x["caption_options"][:2] if c.strip()]
            read = {"angle": x["angle"][:400], "cultural_context": x["cultural_context"][:300],
                    "humor_mechanism": x["humor_mechanism"][:300], "viewer_note": x["viewer_note"][:300],
                    "caption_options": caps, "sensitivity": x["sensitivity"][:200],
                    "seo_flags": [{"tag": t["tag"], "why": t["why"][:120]} for t in rm_t]
                    + [{"keyword": k["keyword"], "why": k["why"][:120]} for k in rm_k],
                    "applied": applied, "label": "AI-suggested"}
            d = dict(i.details or {})
            d["ai_read"] = read
            if applied and (rm_t or rm_k):
                drop_t = {t["tag"].lower() for t in rm_t}
                i.hashtags = [h for h in i.hashtags or [] if (h.get("tag") or "").lower() not in drop_t]
                i.keywords = [k for k in i.keywords or [] if k not in {x["keyword"] for x in rm_k}] or None
                d["seo_removed"] = list(d.get("seo_removed") or []) + [
                    {"tag": t["tag"], "why": f"AI: {t['why'][:100]}"} for t in rm_t] + [
                    {"keyword": k["keyword"], "why": f"AI: {k['why'][:100]}"} for k in rm_k]
            i.details = d
            n += 1
    return {"ideas": n, "applied": applied, "usd": r.get("usd")}


# ------------------------------------------------------------------------------- 4. inspiration & creators
INSPIRATION_SYSTEM = """Interpret one short-form video the owner wants to learn from. You get a scene-by-scene
breakdown (written by another AI from the video) and similar research videos. Explain it like a sharp creative
director talking to this creator: what happens, why it works (hook, pacing, payoff), the comedic or emotional
mechanism, the cultural context a viewer needs, how well it fits his ideal viewer (0-1, with a reason), one original
adaptation he could film (title, what to record, 3-6 scenes, hook, how it differs from the original) and what he
must NOT copy. Category must be one of the creator brief's category keys, or null."""

INSPIRATION_SCHEMA = {"type": "object", "additionalProperties": False,
                      "required": ["what_happens", "why_it_works", "mechanism", "cultural_context", "viewer_fit",
                                   "fit_reason", "category", "adaptation", "do_not_copy"],
                      "properties": {
                          "what_happens": {"type": "string"}, "why_it_works": {"type": "array", "items": {"type": "string"}},
                          "mechanism": {"type": "string"}, "cultural_context": {"type": "string"},
                          "viewer_fit": {"type": "number"}, "fit_reason": {"type": "string"},
                          "category": {"type": ["string", "null"]},
                          "adaptation": {"type": "object", "additionalProperties": False,
                                         "required": ["title", "record", "scenes", "hook", "differs"],
                                         "properties": {"title": {"type": "string"}, "record": {"type": "string"},
                                                        "scenes": {"type": "array", "items": {"type": "string"}},
                                                        "hook": {"type": "string"}, "differs": {"type": "string"}}},
                          "do_not_copy": {"type": "array", "items": {"type": "string"}}}}


async def interpret_inspiration(db_factory, aid: int) -> dict:
    with db_factory() as db:
        a = db.get(InspirationAnalysis, aid)
        if not a or a.status != "ok" or not a.text:
            return {"ok": False, "error": "no breakdown to interpret"}
        cats = list(seed.categories(db))
        payload = {"url": a.url, "creator": a.handle, "breakdown": a.text[:14000],
                   "extracted": {k: v for k, v in (a.summary or {}).items() if k != "comparables"},
                   "similar_research": [{k: c.get(k) for k in ("handle", "views", "outlier_score", "concept")}
                                        for c in ((a.summary or {}).get("comparables") or [])[:5]]}
    r = await ai.call_json(db_factory, "inspiration", INSPIRATION_SYSTEM, payload, INSPIRATION_SCHEMA)
    if not r["ok"]:
        return {"ok": False, "error": r["error"]}
    d = r["data"]
    d["category"] = d.get("category") if d.get("category") in cats else None
    d["viewer_fit"] = max(0.0, min(1.0, float(d.get("viewer_fit") or 0)))
    d["label"] = "AI-suggested"
    with db_factory() as db:
        a = db.get(InspirationAnalysis, aid)
        a.ai = d
        if d["category"] and not a.category:
            a.category = d["category"]
    return {"ok": True, "usd": r.get("usd")}


CREATORS_SYSTEM = """Read the watchlist creators' OWN recent posts (views vs that creator's own median are measured).
For each creator: their recurring formats, what beat their own normal and why, and one takeaway this small creator
can actually use (not "be famous"). Cite post URLs from the input only."""
CREATORS_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["creators"], "properties": {
    "creators": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                            "required": ["handle", "recurring_formats", "what_beats_normal", "takeaway",
                                                         "cite_urls"],
                                            "properties": {"handle": {"type": "string"},
                                                           "recurring_formats": {"type": "array", "items": {"type": "string"}},
                                                           "what_beats_normal": {"type": "string"},
                                                           "takeaway": {"type": "string"},
                                                           "cite_urls": {"type": "array", "items": {"type": "string"}}}}}}}


async def interpret_creators(db_factory) -> dict:
    from . import influencers
    with db_factory() as db:
        profs = influencers.all_profiles(db)
        rows = influencers.latest_rows(db, [p["handle"] for p in profs], days=60)
        payload = {"creators": [{"handle": p["handle"], "name": p["label_name"], "facts": p["facts"],
                                 "posts": [{"url": v.url, "caption": (v.caption or "")[:140], "views": v.views,
                                            "seconds": v.duration_s} for v in rows.get(p["handle"], [])[:12]]}
                                for p in profs]}
    if not payload["creators"]:
        return {"ok": True, "skipped": "no creator posts yet"}
    ih = _h(payload)
    with db_factory() as db:
        last = _last_insight(db, "creators")
        if last and last.inputs_hash == ih:
            return {"ok": True, "skipped": "no new creator posts"}
    r = await ai.call_json(db_factory, "creators", CREATORS_SYSTEM, payload, CREATORS_SCHEMA)
    if not r["ok"]:
        return {"ok": False, "error": r["error"]}
    urls = {p["url"] for c in payload["creators"] for p in c["posts"]}
    handles = {c["handle"] for c in payload["creators"]}
    kept = []
    for c in r["data"]["creators"]:
        if c["handle"] not in handles:
            continue
        c["cite_urls"] = [u for u in c["cite_urls"] if u in urls]  # never cite something that is not in the data
        kept.append(c)
    _save_insight(db_factory, "creators", {"creators": kept, "label": "AI-suggested"}, ih, r.get("usd"))
    return {"ok": True, "creators": len(kept)}


# ------------------------------------------------------------------------------- 5. pre-publication check
PRECHECK_SYSTEM = """Review a finished TikTok before it is posted. You get 4 frames (start, 25%, 50%, 85%), the
measured checks (length, loudness, pauses, framing, timing), the caption, hashtags and the research behind it.
Judge it for the ideal viewer in the creator brief: does the first frame/second hook, is it clear without context,
does the caption help search (main phrase early) and sound like him, do the hashtags describe this video. Give at
most 4 concrete fixes in priority order. Do not repeat the measured numbers back as new findings and do not invent
metrics. verdict: ready (post as is), small_fixes, or rework."""
PRECHECK_SCHEMA = {"type": "object", "additionalProperties": False,
                   "required": ["hook_read", "hook_strength", "clarity", "viewer_fit", "caption_feedback",
                                "hashtag_feedback", "fixes", "verdict"],
                   "properties": {"hook_read": {"type": "string"}, "hook_strength": {"type": "integer"},
                                  "clarity": {"type": "string"}, "viewer_fit": {"type": "string"},
                                  "caption_feedback": {"type": "string"}, "hashtag_feedback": {"type": "string"},
                                  "fixes": {"type": "array", "items": {"type": "string"}},
                                  "verdict": {"type": "string", "enum": ["ready", "small_fixes", "rework"]}}}


def keyframes(path, duration: float, n: int = 4) -> list[tuple[str, str]]:
    out = []
    for frac in (0.02, 0.25, 0.5, 0.85)[:n]:
        t = max(0.1, duration * frac)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(path),
                            "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "6", "-f", "image2", "-c:v", "mjpeg", "-"],
                           capture_output=True, timeout=60, check=False)
        if r.returncode == 0 and r.stdout:
            out.append(("image/jpeg", base64.b64encode(r.stdout).decode()))
    return out


def deterministic_checks(db, p: ContentPackage) -> list[dict]:
    """Measured, rule-based checks (always available, no AI)."""
    from . import intel
    from .studio import media
    checks = []
    vid = db.get(MediaAsset, p.render_asset_id or p.source_asset_id) if (p.render_asset_id or p.source_asset_id) else None
    src = db.get(MediaAsset, p.source_asset_id) if p.source_asset_id else None
    pr = (vid.probe if vid else None) or {}
    if pr:
        vertical = (pr.get("height") or 0) > (pr.get("width") or 0)
        checks.append({"check": "Vertical 9:16", "ok": vertical, "value": f"{pr.get('width')}x{pr.get('height')}"})
        lo, hi = media.TARGETS.get(p.category or "general", media.TARGETS["general"])
        d = pr.get("duration") or 0
        checks.append({"check": f"Length {lo}-{hi} s for this category", "ok": lo <= d <= hi + 5, "value": f"{d:.1f} s"})
    an = (src.analysis if src else None) or {}
    if an.get("integrated_lufs_est") is not None and not (p.render_asset_id and "loudnorm" in ((p.edit_spec or {}).get("enhance") or [])):
        v = an["integrated_lufs_est"]
        checks.append({"check": "Audio level near -14 LUFS", "ok": -18 <= v <= -10, "value": f"{v} LUFS"})
    if an.get("silence_share") is not None and not (p.edit_spec or {}).get("jumpcut"):
        checks.append({"check": "Pauses under 15%", "ok": an["silence_share"] <= 0.15, "value": f"{round(an['silence_share'] * 100)}%"})
    cap = (p.caption or "").strip()
    checks.append({"check": "Caption written", "ok": bool(cap), "value": f"{len(cap)} characters"})
    kws = [k["keyword"] for k in ((p.research or {}).get("keywords") or [])]
    if kws:
        has = any(k.lower() in cap.lower() for k in kws[:5])
        checks.append({"check": "A researched search phrase is in the caption", "ok": has, "value": ", ".join(kws[:3])})
    tags = [h.get("tag") for h in p.hashtags or []]
    checks.append({"check": "3-6 hashtags", "ok": 3 <= len(tags) <= 6, "value": str(len(tags))})
    if p.scheduled_for:
        timing = intel.posting_times(db, seed.get_setting(db, "posting_slots_et") or [])
        checks.append({"check": "Scheduled", "ok": True, "value": p.scheduled_for.isoformat(),
                       "note": f"best window estimate {timing.get('best_window_et')}"})
    return checks


async def precheck(db_factory, pid: int) -> dict:
    from .studio import storage
    with db_factory() as db:
        p = db.get(ContentPackage, pid)
        if not p:
            return {"ok": False, "error": "not found"}
        checks = deterministic_checks(db, p)
        vid = db.get(MediaAsset, p.render_asset_id or p.source_asset_id) if (p.render_asset_id or p.source_asset_id) else None
        path = storage.path_for(vid.storage_key) if vid else None
        dur = ((vid.probe or {}).get("duration") or 0) if vid else 0
        payload = {"title": p.title, "category": p.category, "caption": p.caption,
                   "hashtags": [h.get("tag") for h in p.hashtags or []], "sound": p.sound,
                   "scheduled_for": p.scheduled_for.isoformat() if p.scheduled_for else None,
                   "measured_checks": checks, "research": {k: (p.research or {}).get(k) for k in ("keywords", "timing")}}
        on, why = ai.available(db)
    out = {"checks": checks, "at": dt.datetime.now(UTC).isoformat()}
    if on:
        import asyncio
        frames = await asyncio.to_thread(keyframes, path, dur) if path and path.exists() and dur else []
        r = await ai.call_json(db_factory, "precheck", PRECHECK_SYSTEM, payload, PRECHECK_SCHEMA, images=frames)
        if r["ok"]:
            d = r["data"]
            d["hook_strength"] = max(0, min(10, int(d.get("hook_strength") or 0)))
            d["fixes"] = d["fixes"][:4]
            out["ai"] = d | {"frames": len(frames), "label": "AI-suggested"}
        else:
            out["ai_error"] = r["error"]
    else:
        out["ai_error"] = f"AI review is off: {why}"
    with db_factory() as db:
        p = db.get(ContentPackage, pid)
        p.research = {**(p.research or {}), "precheck": out}
    return {"ok": True, **out}


# ------------------------------------------------------------------------------- 6. performance, taste, lab
PERFORMANCE_SYSTEM = """Interpret this creator's own results. x_usual is a post's views divided by the median of
the 10 posts before it (measured). Say what is working and what is not, each finding citing the post ids that show
it (from the input only). Then up to 3 hypotheses with a concrete test, and 3 things to do next week. Be honest about
small samples: with fewer than 5 posts behind a pattern, call it a hunch. Never invent numbers."""
PERFORMANCE_SCHEMA = {"type": "object", "additionalProperties": False,
                      "required": ["headline", "working", "not_working", "hypotheses", "next_week"],
                      "properties": {"headline": {"type": "string"},
                                     "working": {"type": "array", "items": {"$ref": "#/$defs/f"}},
                                     "not_working": {"type": "array", "items": {"$ref": "#/$defs/f"}},
                                     "hypotheses": {"type": "array", "items": {
                                         "type": "object", "additionalProperties": False, "required": ["hypothesis", "test"],
                                         "properties": {"hypothesis": {"type": "string"}, "test": {"type": "string"}}}},
                                     "next_week": {"type": "array", "items": {"type": "string"}}},
                      "$defs": {"f": {"type": "object", "additionalProperties": False, "required": ["finding", "post_ids"],
                                      "properties": {"finding": {"type": "string"},
                                                     "post_ids": {"type": "array", "items": {"type": "string"}}}}}}


async def performance_review(db_factory, force: bool = False) -> dict:
    from . import lab
    with db_factory() as db:
        vids = lab.indexed_videos(db)
        vids.sort(key=lambda v: v["create_time"], reverse=True)
        posts = [{"id": v["item_id"], "posted": v["create_time"].isoformat(), "seconds": v.get("duration"),
                  "views": v["views"], "x_usual": v["views_index"], "finish_rate": v.get("completion"),
                  "avg_watch_s": v.get("avg_watch"), "new_followers": v.get("new_followers"),
                  "shares": v.get("shares"), "category": (v.get("categories") or [None])[0],
                  "caption": (v.get("caption") or "")[:100],
                  "sources": [(s.get("key"), s.get("pct")) for s in (v.get("sources") or [])][:4]} for v in vids[:40]]
        att = lab.attribution(db)
    if len(posts) < 5:
        return {"ok": True, "skipped": "fewer than 5 indexed posts"}
    payload = {"posts": posts, "impression_sources": att}
    ih = _h(payload)
    with db_factory() as db:
        last = _last_insight(db, "performance")
        if not force and last and (last.inputs_hash == ih or dt.datetime.now(UTC) - last.created_at < dt.timedelta(days=6)):
            return {"ok": True, "skipped": "reviewed recently"}
    r = await ai.call_json(db_factory, "performance", PERFORMANCE_SYSTEM, payload, PERFORMANCE_SCHEMA)
    if not r["ok"]:
        return {"ok": False, "error": r["error"]}
    ids = {p["id"] for p in posts}
    d, dropped = r["data"], 0
    for k in ("working", "not_working"):
        keep = []
        for f in d[k]:
            f["post_ids"] = [i for i in f["post_ids"] if i in ids]
            if f["post_ids"]:
                keep.append(f)
            else:
                dropped += 1  # a finding with no real posts behind it is not shown
        d[k] = keep
    d["dropped_unsupported"] = dropped
    d["posts_considered"] = len(posts)
    d["label"] = "AI-suggested (from measured data)"
    _save_insight(db_factory, "performance", d, ih, r.get("usd"))
    return {"ok": True, "findings": len(d["working"]) + len(d["not_working"]), "dropped": dropped}


TASTE_SYSTEM = """Summarise the owner's taste from his verdicts on past video ideas (the idea, its category and
source, and what he said). Write what he likes, what he dislikes, and notes for the strategist writing his next
ideas. Only conclude what the verdicts show; with one verdict, say it is a single data point."""
TASTE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["likes", "dislikes", "notes_for_strategist"],
                "properties": {"likes": {"type": "array", "items": {"type": "string"}},
                               "dislikes": {"type": "array", "items": {"type": "string"}},
                               "notes_for_strategist": {"type": "array", "items": {"type": "string"}}}}


async def taste_memo(db_factory) -> dict:
    from . import feedback
    with db_factory() as db:
        rows = feedback.active_rows(db)
        items = [{"verdict": feedback.KINDS[r.kind], "title": r.title, "category": r.category, "format": r.format_key,
                  "source": (r.snapshot or {}).get("source") or "library", "note": r.note,
                  "hook": (r.snapshot or {}).get("hook")} for r in rows][-60:]
        last = _last_insight(db, "taste")
    if len(items) < 3:
        return {"ok": True, "skipped": "fewer than 3 verdicts"}
    if last and last.data.get("votes") == len(items):
        return {"ok": True, "skipped": "no new verdicts"}
    r = await ai.call_json(db_factory, "taste", TASTE_SYSTEM, {"verdicts": items}, TASTE_SCHEMA)
    if not r["ok"]:
        return {"ok": False, "error": r["error"]}
    _save_insight(db_factory, "taste", r["data"] | {"votes": len(items), "label": "AI-suggested"}, _h(items), r.get("usd"))
    return {"ok": True, "votes": len(items)}


LAB_SYSTEM = """Explain each algorithm experiment in plain language for the creator. The verdict and the 90%
intervals are computed by statistics and are final: never call a winner the statistics did not call, and set
claims_winner true only if the input has a winner. Say what the numbers mean, how sure we are, and the next step."""
LAB_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["experiments"], "properties": {
    "experiments": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                               "required": ["key", "reading", "claims_winner", "next_step"],
                                               "properties": {"key": {"type": "string"}, "reading": {"type": "string"},
                                                              "claims_winner": {"type": "boolean"},
                                                              "next_step": {"type": "string"}}}}}}


async def interpret_lab(db_factory) -> dict:
    with db_factory() as db:
        exps = {e.key: {"title": e.title, "hypothesis": e.hypothesis, "arms": e.arms, "result": e.result}
                for e in db.scalars(select(Experiment).where(Experiment.status.in_(("running", "concluded"))))}
    if not exps:
        return {"ok": True, "skipped": "no experiments"}
    strip = {k: {**v, "result": {kk: vv for kk, vv in (v["result"] or {}).items() if kk != "evaluated_at"}} for k, v in exps.items()}
    ih = _h(strip)
    with db_factory() as db:
        last = _last_insight(db, "lab")
        if last and last.inputs_hash == ih:
            return {"ok": True, "skipped": "results unchanged"}
    r = await ai.call_json(db_factory, "lab", LAB_SYSTEM, {"experiments": strip}, LAB_SCHEMA)
    if not r["ok"]:
        return {"ok": False, "error": r["error"]}
    out, corrected = [], 0
    for x in r["data"]["experiments"]:
        e = exps.get(x["key"])
        if not e:
            continue
        has_winner = bool((e["result"] or {}).get("winner"))
        if x["claims_winner"] != has_winner:  # the statistics decide; a contradicting reading is replaced
            corrected += 1
            x = {"key": x["key"], "claims_winner": has_winner, "next_step": x["next_step"], "corrected": True,
                 "reading": f"{(e['result'] or {}).get('verdict')} (the AI reading contradicted the statistics and was not used)"}
        out.append(x)
    _save_insight(db_factory, "lab", {"experiments": out, "corrected": corrected, "label": "AI-suggested"}, ih, r.get("usd"))
    return {"ok": True, "experiments": len(out), "corrected": corrected}


# ------------------------------------------------------------------------------- daily driver
async def run_daily(db_factory) -> dict:
    """Run before the radar: read new research; after it: weekly readings. Each part fails on its own."""
    out = {}
    for name, fn in (("research_reads", lambda: classify_research(db_factory)),
                     ("taste", lambda: taste_memo(db_factory)),
                     ("performance", lambda: performance_review(db_factory)),
                     ("lab", lambda: interpret_lab(db_factory)),
                     ("creators", lambda: interpret_creators(db_factory))):
        try:
            out[name] = await fn()
        except Exception as e:  # noqa: BLE001
            log("ai", f"{name} failed", error=type(e).__name__)
            out[name] = {"ok": False, "error": type(e).__name__}
    return out
