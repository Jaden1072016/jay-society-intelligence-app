"""Hybrid recommendation layer: AI interprets, the math decides.

The model (one inexpensive Claude model, Haiku by default) does what rules cannot: reads the research like a person,
recognises the humor and the cultural context, and writes original concepts for the owner's ideal viewer. It never
gets the last word. Every concept it returns is checked here against the real research before it can be shown:

  * it must cite at least one small creator's own original breakout (proof) by id, and the ids must exist;
  * a reaction concept must name a real, fresh clip from the research (not an original small creator's video);
  * the category must be one of the owner's, the concept must not be one the owner marked "already done";
  * it is scored on the same ten dimensions as library ideas (using the cited proof), must clear the owner's
    minimum score, and its hashtags/keywords go through the same SEO validation.

Concepts that fail are dropped with the reason (no filler). Off by default: it needs ANTHROPIC_API_KEY on Railway
AND the owner turning on `ai_engine.enabled`. Spend is capped in dollars (budget provider "anthropic_usd",
1 unit = $0.001) and every call is logged with its token counts and cost, never its content.
"""
from __future__ import annotations

import datetime as dt
import json
import math

from . import budget, concepts, feedback, seed, seo, targets
from .config import get_settings
from .logging_setup import log

UTC = dt.timezone.utc
PROVIDER = "anthropic_usd"  # budget units: $0.001
# $ per million tokens (input, output) for prompts under 100K tokens; cache reads cost 0.1x input, writes 1.25x
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00), "claude-opus-5-5": (4.00, 20.00)}
DEFAULTS = {"enabled": False, "model": "claude-haiku-5-5", "ideas_model": "claude-haiku-5-5",
            "monthly_usd_cap": 2.0, "daily_usd_cap": 0.30, "max_ideas": 5, "mode": "auto", "compare_ai_slots": 2}

TYPES = ["original_personality", "original_commentary", "original_gameplay", "original_performance",
         "original_interaction", "repost_influencer_clip", "music_edit", "faceless_compilation", "low_effort_repost",
         "uncertain"]


def config(db) -> dict:
    return {**DEFAULTS, **(seed.get_setting(db, "ai_engine") or {})}


def available(db) -> tuple[bool, str]:
    if not get_settings().anthropic_api_key:
        return False, "ANTHROPIC_API_KEY is not set on Railway"
    if not config(db)["enabled"]:
        return False, "the AI layer is turned off (Settings: ai_engine.enabled)"
    return True, "on"


def cost_usd(model: str, usage: dict) -> float:
    pin, pout = PRICES.get(model, PRICES["claude-sonnet-5-5"])
    inp = usage.get("input_tokens", 0) or 0
    cr = usage.get("cache_read_input_tokens", 0) or 0
    cw = usage.get("cache_creation_input_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0  # includes thinking tokens
    return (inp * pin + cr * pin * 0.1 + cw * pin * 1.25 + out * pout) / 1e6


def _ensure_budget(db, cfg: dict):
    b = db.get(budget.Budget, PROVIDER)
    monthly, daily = int(cfg["monthly_usd_cap"] * 1000), int(cfg["daily_usd_cap"] * 1000)
    if b is None:  # insert-if-absent: concurrent first calls must not collide
        from sqlalchemy.dialects.postgresql import insert
        db.execute(insert(budget.Budget).values(provider=PROVIDER, monthly_cap=monthly, daily_cap=daily,
                                                per_call_max=PER_CALL_MAX_MILLS, enabled=True)
                   .on_conflict_do_nothing(index_elements=["provider"]))
        b = db.get(budget.Budget, PROVIDER)
    b.monthly_cap, b.daily_cap, b.per_call_max = monthly, daily, PER_CALL_MAX_MILLS
    db.flush()
    return b


# Per task: (max input tokens, max output tokens incl. thinking, effort, answer-cache days). Inputs over the limit
# are refused before any spend; callers trim their payloads to fit.
TASKS = {
    "classify": (30000, 8000, "low", 30),
    "ideas": (45000, 14000, "medium", 1),
    "enrich": (30000, 8000, "low", 1),
    "inspiration": (25000, 4000, "low", 90),
    "caption": (8000, 1200, "low", 7),
    "precheck": (20000, 3000, "low", 7),
    "performance": (30000, 4000, "medium", 7),
    "taste": (15000, 2000, "low", 7),
    "lab": (15000, 2000, "low", 7),
    "creators": (20000, 3000, "low", 7),
}
PER_CALL_MAX_MILLS = 60  # no single call may reserve more than $0.06
IMAGE_TOKENS = 450       # conservative per small keyframe (360x640)
_sem = None


def _semaphore():
    import asyncio
    global _sem
    if _sem is None:
        _sem = asyncio.Semaphore(2)
    return _sem


def est_tokens(text: str) -> int:
    return len(text) // 3 + 1  # conservative (real English/JSON is ~4 chars per token)


def worst_case_mills(model: str, input_tokens: int, max_tokens: int) -> int:
    """The most this call can cost: every input token billed as a cache write (1.25x) plus all output tokens."""
    pin, pout = PRICES.get(model, PRICES["claude-sonnet-5-5"])
    return max(1, math.ceil((input_tokens * pin * 1.25 + max_tokens * pout) / 1e6 * 1000))


def _record(db_factory, **kw) -> None:
    from .models import AICall
    with db_factory() as db:
        db.add(AICall(**kw))


async def call_json(db_factory, purpose: str, system: str, payload: dict, schema: dict, *, model: str | None = None,
                    images: list[tuple[str, str]] | None = None, use_cache: bool = True, **_legacy) -> dict:
    """One structured-output call under the dollar budget. Returns {"ok", "data"|"error", "usd", "usage", "cached"}.

    Guarantees: the creator brief and task instructions are sent as cached system blocks; identical requests within
    the task's cache window are answered from the database for $0; the input must fit the task's token limit; the
    worst-case cost is reserved under a row lock before the call (so concurrent calls can never jointly exceed the
    daily or monthly cap) and the actual cost from the response's token counts is settled after it."""
    import hashlib

    from . import ai_context
    from .models import AIResult
    max_in, max_out, effort, ttl_days = TASKS.get(purpose, (20000, 4000, "low", 1))
    with db_factory() as db:
        cfg = config(db)
        model = model or cfg["model"]
        brief = ai_context.brief_text(db)
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    n_in = est_tokens(brief) + est_tokens(system) + est_tokens(body) + IMAGE_TOKENS * len(images or [])
    if n_in > max_in:
        return {"ok": False, "error": f"input too large for '{purpose}' ({n_in} > {max_in} tokens)", "usd": 0.0}
    key = hashlib.sha256("|".join([purpose, model, ai_context.digest(brief), ai_context.digest(system), body,
                                   *[ai_context.digest(b64) for _t, b64 in (images or [])]]).encode()).hexdigest()
    now = dt.datetime.now(UTC)
    if use_cache:
        with db_factory() as db:
            hit = db.get(AIResult, key)
            if hit is not None and hit.expires_at > now:
                data = hit.data
            else:
                data = None
        if data is not None:
            _record(db_factory, purpose=purpose, model=model, ok=True, cached=True, usd=0.0)
            return {"ok": True, "data": data, "usd": 0.0, "usage": {}, "cached": True}
    est_mills = worst_case_mills(model, n_in, max_out)
    with db_factory() as db:
        _ensure_budget(db, cfg)
        try:
            rid = budget.reserve(db, PROVIDER, est_mills, note=purpose)
        except budget.BudgetRefused as e:
            log("ai", "budget refused", purpose=purpose, reason=str(e))
            return {"ok": False, "error": f"AI budget: {e}", "usd": 0.0}
    import anthropic  # imported here so the app runs without it when the AI layer is off
    used, usage, usd, stop, err = 0, {}, 0.0, None, None
    try:
        content: list = [{"type": "image", "source": {"type": "base64", "media_type": t, "data": b64}}
                         for t, b64 in (images or [])]
        content.append({"type": "text", "text": body})
        async with _semaphore():
            client = anthropic.AsyncAnthropic(api_key=get_settings().anthropic_api_key, max_retries=2, timeout=120)
            resp = await client.messages.create(
                model=model, max_tokens=max_out,
                system=[{"type": "text", "text": brief, "cache_control": {"type": "ephemeral"}},
                        {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": content}],
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            )
        usage = {k: getattr(resp.usage, k, 0) or 0 for k in
                 ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}
        usd = cost_usd(model, usage)
        used = max(1, math.ceil(usd * 1000))
        stop = resp.stop_reason
        log("ai", "call", purpose=purpose, model=model, stop=stop, usd=round(usd, 5), **usage)
        if stop == "refusal":
            err = "the model declined"
        elif stop == "max_tokens":
            err = "answer was cut off (max_tokens)"
        else:
            text = next((b.text for b in resp.content if b.type == "text"), "")
            data = json.loads(text)
            if use_cache:
                with db_factory() as db:
                    row = db.get(AIResult, key) or AIResult(key=key, purpose=purpose, model=model, data=data,
                                                            expires_at=now)
                    row.data, row.usd, row.expires_at = data, usd, now + dt.timedelta(days=ttl_days)
                    db.merge(row)
            return {"ok": True, "data": data, "usd": usd, "usage": usage, "cached": False}
        return {"ok": False, "error": err, "usd": usd, "usage": usage}
    except anthropic.APIStatusError as e:
        err = f"AI service returned {e.status_code}"
        log("ai", "api error", purpose=purpose, status=e.status_code)
        return {"ok": False, "error": err, "usd": 0.0}
    except anthropic.APIConnectionError:
        err = "AI service unreachable"
        return {"ok": False, "error": err, "usd": 0.0}
    except json.JSONDecodeError:
        err = "AI answer was not valid JSON"
        return {"ok": False, "error": err, "usd": usd, "usage": usage}
    finally:
        with db_factory() as db:
            budget.settle(db, PROVIDER, rid, est_mills, used, None)
        _record(db_factory, purpose=purpose, model=model, ok=err is None, cached=False,
                input_tokens=usage.get("input_tokens", 0), output_tokens=usage.get("output_tokens", 0),
                cache_read_tokens=usage.get("cache_read_input_tokens", 0),
                cache_write_tokens=usage.get("cache_creation_input_tokens", 0), usd=usd,
                reserved_usd=est_mills / 1000, stop_reason=stop, error=err)


def spend(db) -> dict:
    """Actual AI usage from the call ledger (dollars from real token counts) and the budget state."""
    from sqlalchemy import case, func, select

    from .models import AICall
    now = dt.datetime.now(UTC)
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cfg = config(db)

    def agg(since):
        r = db.execute(select(func.count(), func.coalesce(func.sum(AICall.usd), 0.0),
                              func.coalesce(func.sum(AICall.input_tokens), 0), func.coalesce(func.sum(AICall.output_tokens), 0),
                              func.coalesce(func.sum(AICall.cache_read_tokens), 0),
                              func.coalesce(func.sum(case((AICall.cached.is_(True), 1), else_=0)), 0))
                       .where(AICall.at >= since)).one()
        return {"calls": int(r[0]), "usd": round(float(r[1]), 4), "input_tokens": int(r[2]), "output_tokens": int(r[3]),
                "cache_read_tokens": int(r[4]), "answers_from_cache": int(r[5])}
    by_purpose = {p: {"calls": int(c), "usd": round(float(u), 4)} for p, c, u in db.execute(
        select(AICall.purpose, func.count(), func.coalesce(func.sum(AICall.usd), 0.0)).where(AICall.at >= month)
        .group_by(AICall.purpose)).all()}
    m, d = agg(month), agg(day)
    return {"month": m, "today": d, "by_purpose": by_purpose, "monthly_cap_usd": cfg["monthly_usd_cap"],
            "daily_cap_usd": cfg["daily_usd_cap"], "month_pct": round(m["usd"] / cfg["monthly_usd_cap"], 3)
            if cfg["monthly_usd_cap"] else None}


# ------------------------------------------------------------------------------- 1. classification
CLASSIFY_SYSTEM = """You label short-form research videos for @thejaysociety, a small TikTok creator.
Ideal viewer: English-speaking, US, 18-29, into streamer culture, comedy, gaming entertainment, hip-hop and R&B,
dating humor, reactions and personality-led entertainment.

For each video decide what it IS, from the caption, the description and the account (never from the username alone):
- original_personality: the creator's own talking, skit, story or opinion
- original_commentary: the creator transforms someone else's clip with their own commentary (most of the value is theirs)
- original_gameplay: the creator's own gameplay with their own commentary
- original_performance: the creator's own dance, music or performance
- original_interaction: the creator's own interviews, video chats or social interactions
- repost_influencer_clip: a clip of someone else (usually a famous streamer) reposted with little added
- music_edit: an edit carried by a song
- faceless_compilation: compilation with no creator on camera
- low_effort_repost: TV/show clips, stolen content, gameplay-under-clip filler
- uncertain: not enough information
Also: the humor style (one short phrase, e.g. "self-roast", "awkward cringe", "absurd escalation"), the comedic
mechanism in one sentence (why it is funny or gripping), the cultural context a viewer needs (who/what it
references, or "none"), whether it fits the ideal viewer in the creator brief (0-1) with a reason, up to 5 search
terms that genuinely describe this exact video (SEO), and your confidence. Say "uncertain" rather than guess."""

CLASSIFY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["videos"],
    "properties": {"videos": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["id", "type", "humor", "mechanism", "context", "viewer_fit", "viewer_reason", "seo_terms",
                     "confidence"],
        "properties": {
            "id": {"type": "integer"}, "type": {"type": "string", "enum": TYPES},
            "humor": {"type": "string"}, "mechanism": {"type": "string"}, "context": {"type": "string"},
            "seo_terms": {"type": "array", "items": {"type": "string"}},
            "viewer_fit": {"type": "number"}, "viewer_reason": {"type": "string"},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]}}}}},
}


def video_brief(i: int, p: dict) -> dict:
    d = p["d"]
    return {"id": i, "handle": d["handle"], "followers": d.get("followers"), "caption": (d.get("caption") or "")[:300],
            "description": d.get("concept"), "hook": d.get("hook_visual"), "format": d.get("template"),
            "seconds": d.get("duration_s"), "views": d.get("views"), "x_usual": d.get("outlier_score"),
            "posted": d.get("posted_at")}


# ------------------------------------------------------------------------------- 2. concepts
IDEAS_SYSTEM = """You are the creative strategist for @thejaysociety, a small TikTok creator (about 1.5K followers).
Write original video concepts he can film himself this week.

Ideal viewer: English-speaking, US, 18-29; streamer culture, comedy, gaming entertainment, hip-hop and R&B, dating
humor, reactions, interviews, personality-led entertainment. Gaming is only one part of the brand.

You get: the owner's categories with research weights, PROOF (small creators' own original videos that beat their
usual views; the only evidence a format works), MATERIAL (fresh viral clips: things to react to or talk about,
never formats to copy), INFLUENCERS (what big creators post on their own accounts: context, never a view target),
and FEEDBACK (the owner's verdicts on earlier ideas: follow them).

Rules:
- Every concept cites at least one PROOF id it is based on. Do not invent ids, numbers or creators.
- A reaction or commentary concept names one MATERIAL id as its target and gives his own angle on it.
- Be specific: exact scenes, lines or questions he can shoot, not "react to a viral video". The joke or the hook
  must be clear from your text.
- Original: change the premise, the point of view or the format so it is his, never a copy of the proof video. Say
  in one sentence how it differs.
- Respect the feedback: nothing marked "Already done this", nothing like what was "Not my style" or "Too generic".
- Fewer is better: return only concepts you would bet on (0 to 5). If the evidence is thin, return fewer.
- Hashtags and keywords must describe this exact video. No generic tags (#fyp, #viral), no creator names it is not
  about. Captions are short, lowercase is fine, at most two emojis, no hashtags in the sentence."""

IDEAS_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["concepts"],
    "properties": {"concepts": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["category", "title", "record", "hook", "scenes", "why_entertaining", "why_audience", "why_return",
                     "differs", "proof_ids", "target_id", "target_angle", "caption", "hashtags", "keywords",
                     "duration_s"],
        "properties": {
            "category": {"type": "string"}, "title": {"type": "string"}, "record": {"type": "string"},
            "hook": {"type": "string"}, "scenes": {"type": "array", "items": {"type": "string"}},
            "why_entertaining": {"type": "string"}, "why_audience": {"type": "string"},
            "why_return": {"type": "string"}, "differs": {"type": "string"},
            "proof_ids": {"type": "array", "items": {"type": "integer"}},
            "target_id": {"type": ["integer", "null"]}, "target_angle": {"type": ["string", "null"]},
            "caption": {"type": "string"}, "hashtags": {"type": "array", "items": {"type": "string"}},
            "keywords": {"type": "array", "items": {"type": "string"}}, "duration_s": {"type": "integer"}}}}},
}


def ideas_payload(g: dict, now: dt.datetime, fb: list[dict], infl: list[dict], max_ideas: int = 5) -> tuple[dict, dict]:
    """The model's input, built from the same gathered research the math uses. Returns (payload, id map)."""
    from .radar import is_proof
    ids: dict[int, dict] = {}
    proof, material = [], []
    for i, p in enumerate(g["pool"]):
        if is_proof(p):
            ids[i] = p
            proof.append({**video_brief(i, p), "category": p["cat"], "type": p["c"]["type"]})
    tl = targets.candidates(g["pool"], now)
    by_url = {p["d"]["url"]: i for i, p in enumerate(g["pool"])}
    for t in tl[:15]:
        i = by_url.get(t["url"])
        if i is not None:
            ids[i] = g["pool"][i]
            material.append({**video_brief(i, g["pool"][i]), "kind": t["kind"]})
    cats = {k: {"label": c.get("label", k), "research_weight": c.get("research_weight")} for k, c in g["cats"].items()}
    payload = {"today": now.date().isoformat(), "max_concepts": max_ideas, "categories": cats,
               "proof": proof, "material": material, "influencers": infl[:6], "feedback": fb[:30]}
    return payload, ids


def validate(concepts_in: list[dict], g: dict, ids: dict[int, dict], related: dict, now: dt.datetime,
             eff: dict, prefs: dict) -> tuple[list[dict], list[dict]]:
    """The math half: keep only concepts the research supports. Returns (candidates, rejected with reasons)."""
    from .radar import is_proof, score_group
    ok, bad = [], []
    tl = {t["url"]: t for t in targets.candidates(g["pool"], now)}
    min_score = float(prefs.get("min_score", 70))
    for c in concepts_in:
        why = None
        cat = c.get("category")
        members = [ids[i] for i in c.get("proof_ids") or [] if i in ids and is_proof(ids[i])]
        tgt = None
        if cat not in g["cats"]:
            why = f"unknown category '{cat}'"
        elif not members:
            why = "cites no real small-creator original video"
        elif not any(m["cat"] == cat for m in members):
            why = "none of its proof videos are in this category"
        elif (c.get("title") or "").strip().lower() in eff["done_titles"]:
            why = "you marked it as already done"
        if not why and c.get("target_id") is not None:
            tp = ids.get(c["target_id"])
            t = tl.get(tp["d"]["url"]) if tp else None
            if not t:
                why = "its reaction target is not a fresh clip from the research"
            else:
                tgt = targets.describe(t)
                if c.get("target_angle"):
                    tgt["angle"] = c["target_angle"]
        if why:
            bad.append({"title": c.get("title"), "why": why})
            continue
        arch = {"key": "ai", "why_return": c.get("why_return"), "entertainment": c.get("why_entertaining"),
                "why_audience": c.get("why_audience"), "duration_s": c.get("duration_s") or 30,
                "sound": "Original audio (your voice)", "variants": [{"title": c["title"]}]}
        cand = score_group(cat, arch, members, g, related, now)
        new, notes = feedback.adjust(cand["score"], cat, "ai", eff)
        if notes:
            cand["score_before_feedback"], cand["score"] = cand["score"], new
        cand["feedback_applied"] = notes
        if cand["score"] < min_score:
            bad.append({"title": c.get("title"), "why": f"score {cand['score']} is below your minimum {min_score:g}"})
            continue
        text = " ".join([c["title"], c["record"], c["hook"], " ".join(c.get("scenes") or []), c.get("caption", ""),
                         " ".join(c.get("keywords") or []), (tgt or {}).get("caption") or ""])
        vocab = seo.vocab(text, g["cats"][cat].get("include_terms", []), [h.lstrip("#") for h in c.get("hashtags") or []])
        tags, dropped_t = seo.clean_hashtags(
            [{"tag": "#" + h.lstrip("#").lower(), "posts": None, "views": None, "size": "AI-suggested"}
             for h in c.get("hashtags") or []] + [{"tag": "#jaysociety", "posts": None, "views": None, "size": "brand"}],
            text, vocab, g["known"], set())
        kws, dropped_k = seo.clean_keywords(c.get("keywords") or [], text, seo.vocab(c["title"] + " " + " ".join(
            c.get("keywords") or [])), g["known"])
        cand.update({"hold": None, "target": tgt, "source": "ai", "variant": {
            "title": c["title"], "record": c["record"], "hook": c["hook"], "beats": c.get("scenes") or [],
            "caption": c["caption"], "keywords": kws, "steps": [], "tags": [t["tag"].lstrip("#") for t in tags if t["size"] != "brand"],
            "differs": c.get("differs")}, "ai": {"why_entertaining": c.get("why_entertaining"),
                                                 "why_audience": c.get("why_audience"), "why_return": c.get("why_return"),
                                                 "duration_s": c.get("duration_s"),
                                                 "seo_removed": dropped_t + dropped_k}})
        ok.append(cand)
    ok.sort(key=lambda x: -x["score"])
    return ok, bad


# ------------------------------------------------------------------------------- cost estimates (shown in the app)
def estimate(model: str = "claude-haiku-5-5") -> dict:
    """Monthly cost estimates from measured prompt sizes (see docs/AI_ENGINE.md for the assumptions)."""
    pin, pout = PRICES[model]

    def usd(inp, out, cached=0):
        return round((inp * pin + cached * pin * 0.1 + out * pout) / 1e6, 4)

    per_video_in, per_video_out, sys_tokens = 260, 110, 600
    return {
        "model": model, "prices_per_mtok": {"input": pin, "output": pout},
        "classify_100": usd(100 * per_video_in + 5 * sys_tokens, 100 * per_video_out + 5 * 800),
        "classify_500": usd(500 * per_video_in + 25 * sys_tokens, 500 * per_video_out + 25 * 800),
        "classify_1000": usd(1000 * per_video_in + 50 * sys_tokens, 1000 * per_video_out + 50 * 800),
        "ideas_per_day": usd(12000, 6000), "ideas_per_month": round(30 * usd(12000, 6000), 4),
        "inspiration_video": usd(8 * 1600 + 1500, 900), "caption": usd(700, 300),
        "own_video_prepost": usd(16 * 1600 + 2000, 1500),
    }


async def concepts_for_today(g: dict, related: dict, now: dt.datetime, eff: dict, prefs: dict, db_factory,
                             infl: list[dict]) -> dict:
    """Ask the model for concepts, then validate them. Never raises: the library ideas stand on their own."""
    with db_factory() as db:
        cfg = config(db)
        fb = feedback.for_ai(db)
    payload, ids = ideas_payload(g, now, fb, infl, int(cfg.get("max_ideas", 5)))
    if not payload["proof"]:
        return {"ok": True, "candidates": [], "rejected": [], "note": "no proof videos to build on", "usd": 0.0}
    r = await call_json(db_factory, "ideas", IDEAS_SYSTEM, payload, IDEAS_SCHEMA, model=cfg["ideas_model"])
    if not r["ok"]:
        return {"ok": False, "candidates": [], "rejected": [], "error": r["error"], "usd": r.get("usd", 0.0)}
    ok, bad = validate(r["data"].get("concepts") or [], g, ids, related, now, eff, prefs)
    log("ai", "concepts", returned=len(r["data"].get("concepts") or []), kept=len(ok), rejected=len(bad))
    return {"ok": True, "candidates": ok, "rejected": bad, "usd": r["usd"], "model": cfg["ideas_model"]}
