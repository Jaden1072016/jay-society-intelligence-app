"""Daily Content Radar (radar-3): few, relevant, evidence-backed ideas.

Pipeline
  1. Evidence pool: breakout videos found by targeted vidIQ research in the owner's own categories (plus watchlist
     sweeps), last 30 days, at least 3x the creator's median.
  2. Mandatory gate (jsi.fit): each video must belong to one of the owner's categories, avoid excluded/sensitive
     topics and reach the ideal viewer for that category. Nothing is ranked before it passes.
  3. Group eligible videos into formats (same category, similar template). A format seen from several creators is a
     pattern; one creator is a single data point.
  4. Rank formats: breakout strength 30%, brand + viewer fit 25%, recency 15%, how easy it is to make 15%, small-creator
     signal 10% (format beat fame), own history 5% (the goal is new viewers, so this stays small). Missing data counts
     as weak, never as a free pass.
  5. Output up to 7 researched ideas, at most 2 per category. Only if fewer than 3 are researched, add up to 2
     clearly-labelled speculative ideas (brand-fit search phrases). No filler.
Every idea carries a full brief: concept, why it fits, inspiration links with metrics, the opportunity, hook,
recording steps, duration, caption, keywords, hashtags, sound, posting time, confidence and data freshness.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import statistics
from collections import Counter
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from . import fit, intel, seed
from .db import session_scope
from .models import (
    AccountDaily, BreakoutPost, HashtagSnapshot, OwnVideoSnapshot, RadarIdea, RadarRun, SearchSnapshot, SoundSnapshot,
)

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
VERSION = "radar-3"
EVIDENCE_DAYS = 30
MIN_OUTLIER = 3.0
MAX_IDEAS = 7
PER_CATEGORY = 2

WEIGHTS = {"breakout_strength": 0.30, "fit": 0.25, "recency": 0.15, "replicability": 0.15, "small_creator": 0.10,
           "own_history": 0.05}

# Category-specific production notes (how to record it as Jay Society). Plain guidance, not data.
PRODUCTION = {
    "videochat": ["Record the full session: screen capture of the chat plus your face cam, with both audio sources.",
                  "Clip the single best exchange (setup, then payoff). Cut dead air between lines.",
                  "Blur or crop anyone who looks under 18 and never show personal info on screen."],
    "interviews": ["Lead with your best question; ask it the same way to several people and keep the strongest answers.",
                   "Clip-on or phone mic close to the speaker; street noise kills retention.",
                   "Get verbal consent on camera before posting anyone."],
    "rizz": ["Keep it playful and respectful; the joke is the line or the reaction, not the person.",
             "Show the other person's reaction within the first seconds."],
    "reactions": ["Split screen: source clip on top, your face below (or picture-in-picture).",
                  "React out loud in the first second; pause the source on the key moment and add your line.",
                  "Use short excerpts of the source and add real commentary (fair use risk drops when you transform it)."],
    "talking": ["Straight to camera, eye-level, one take per beat. Start with the payoff line, then tell the story.",
                "Captions on: most viewers watch muted at first."],
    "relatable": ["Act out both sides if needed (outfit or position change per character).",
                  "Put the situation as on-screen text in the first frame (\"POV: ...\")."],
    "dance": ["Full-body framing, phone at chest height, good light. Hit the strongest beat in the first second.",
              "Use the sound inside TikTok so the video is listed under it."],
    "gta": ["Record gameplay + face cam + voice chat (OBS). Clip the funniest 15-40 seconds.",
            "Split screen: gameplay on top, your reaction below; add one line of context as text."],
    "streaming": ["Clip the moment from your stream VOD with chat visible if it adds to the joke.",
                  "Open on the peak moment, then rewind for context only if needed."],
    "lifestyle": ["Show the result or the most interesting moment first, then the how.",
                  "Your personality is the hook: talk to camera between shots."],
}


def _short(n) -> str:
    if n is None:
        return "?"
    for d, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= d:
            return f"{n / d:.1f}".rstrip("0").rstrip(".") + suf
    return str(int(n))


def _tokens(s: str | None) -> set[str]:
    stop = {"a", "an", "the", "of", "to", "and", "with", "on", "in", "video", "videos", "clip", "creator", "none"}
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in stop and len(w) > 1}


_IRREG = {"has": "have", "does": "do", "goes": "go", "is": "are"}


def _base_verb(w: str) -> str:
    lw = w.lower()
    if lw in _IRREG:
        return _IRREG[lw]
    if lw.endswith("ies") and len(lw) > 4:
        return w[:-3] + "y"
    if re.search(r"(sh|ch|x|ss|zz|o)es$", lw):
        return w[:-2]
    if lw.endswith("s") and not lw.endswith("ss"):
        return w[:-1]
    return w


_SUBJECT = (r"^(?:A|An|The)\s+(?:(?:popular|young|male|female|content|twitch|kick|tiktok|gaming|small|black|black-owned)\s+)*"
            r"(?:creator|streamer|player|user|person|man|woman|guy|girl|gamer|host|influencer|comedian|tiktoker)\s+")


def _you(concept: str | None) -> str:
    """vidIQ describes someone else's video ("A creator reacts to..."); turn it into an instruction for you.
    Only rewrites when the subject is followed by a present-tense verb ("reacts", "shares"); anything else is
    kept as a description of the inspiration video."""
    c = (concept or "").strip()
    m = re.match(_SUBJECT + r"(\w+)(\s+and\s+(\w+))?", c, flags=re.I)
    if m and re.search(r"[a-z]s$", m.group(1)) and not m.group(1).lower().endswith(("ss", "ous", "us")):
        verbs = "You " + _base_verb(m.group(1)) + (f" and {_base_verb(m.group(3))}" if m.group(3) else "")
        c = verbs + c[m.end():]
        c = re.sub(r"^(You \w+\s+to)\s+and\s+(\w+)", lambda x: f"{x.group(1)} and {_base_verb(x.group(2))}", c)
        c = re.sub(r"\b(?:himself|herself|themself)\b", "yourself", c)
        c = re.sub(r"\b(?:his|her|their) own\b", "your own", c)
        c = re.sub(r"\b(where|when|as|after|while|because|until|so) (?:he|she)\b", r"\1 you", c)
    return c[:1].upper() + c[1:] if c else c


def _cluster(items: list[dict]) -> list[list[dict]]:
    """Greedy grouping of eligible breakouts by category + similar format (template/style tokens)."""
    groups: list[tuple[str, set[str], list[dict]]] = []
    for it in sorted(items, key=lambda x: -(x["d"]["outlier_score"] or 0)):
        toks = _tokens(f"{it['d'].get('template')} {it['d'].get('style')}")
        for cat, gtoks, members in groups:
            if cat == it["cat"] and toks and gtoks and len(toks & gtoks) / len(toks | gtoks) >= 0.34:
                members.append(it)
                gtoks |= toks
                break
        else:
            groups.append((it["cat"], set(toks), [it]))
    return [m for _c, _t, m in groups]


def _replicability(members: list[dict], feas: float) -> float:
    vals = []
    for m in members:
        e = (m["d"].get("effort") or "").lower()
        v = 0.95 if "hour" in e else 0.75 if "day" in e else 0.45 if "week" in e else feas
        if m["d"].get("barrier"):
            v -= 0.1
        vals.append(v)
    return round(max(0.1, min(1.0, 0.6 * statistics.mean(vals) + 0.4 * feas)), 3)


def _related_keywords(db, cats: dict, prof: dict) -> dict[str, list[str]]:
    """Brand-fit TikTok search phrases per category, from searches seeded by that category (not general trending)."""
    since = dt.datetime.now(UTC) - dt.timedelta(days=7)
    seed_to_cat = {s.lower(): k for k, c in cats.items() for s in c.get("seeds", [])}
    out: dict[str, list[str]] = {k: [] for k in cats}
    for s in db.scalars(select(SearchSnapshot).where(SearchSnapshot.kind == "related", SearchSnapshot.observed_at >= since)
                        .order_by(SearchSnapshot.observed_at.desc())):
        cat = seed_to_cat.get((s.seed or "").lower())
        if not cat:
            continue
        for kw in s.keywords or []:
            a = fit.assess_phrase(kw, cats, prof, prefer=cat)
            if a["eligible"] and a["category"] == cat and kw.lower() not in [x.lower() for x in out[cat]]:
                out[cat].append(kw)
    return out


def _hashtags(db, cat: str, cats: dict, members: list[dict]) -> list[dict]:
    """Tags the breakouts actually used (minus generic ones) + a sized set from TikTok's suggestions."""
    generic = {"fyp", "foryou", "foryoupage", "viral", "fy", "xyzbca", "trending", "funny", "tiktok", "explore", "fypage", "fypシ"}
    cnt = Counter()
    for m in members:
        for t in re.findall(r"#(\w+)", m["d"].get("caption") or ""):
            t = t.lower()
            if t not in generic and not t.endswith("clips") and len(t) > 2:
                cnt[t] += 1
    terms = [re.sub(r"[^a-z0-9]", "", t.lower()) for t in (cats.get(cat) or {}).get("include_terms", [])]
    used = [{"tag": f"#{t}", "posts": None, "views": None, "size": "seen on breakouts", "uses": n}
            for t, n in cnt.most_common(12) if n >= 2 or any(x and (x in t or t in x) for x in terms)][:3]
    sized = [h for h in intel.hashtag_set(db, cat, (cats.get(cat) or {}).get("seeds", []), n=3) if h["size"] != "brand"]
    seen, out = set(), []
    for h in used + sized:
        if h["tag"].lower() not in seen:
            seen.add(h["tag"].lower())
            out.append(h)
    return out[:5]


def _sound(cat: str, members: list[dict], climbers: list[dict]) -> dict | None:
    audio = " ".join(((m["d"].get("audio_mix") or "") for m in members)).lower()
    if cat == "dance":
        good = [s for s in climbers if (s.get("momentum") or 0) > 0 and any(
            g in " ".join(s.get("genres") or []).lower() for g in ("hip", "rap", "r&b", "rnb", "trap", "pop", "dance"))]
        if good:
            s = good[0]
            return {"id": s["id"], "name": s["name"], "artist": s["artist"], "rank": s["rank"],
                    "note": "Climbing on TikTok's Commercial Music Library chart (licensed for business accounts). "
                            "Check the in-app trending sounds too: the chart does not list every viral sound.",
                    "label": "measured"}
        return {"name": "Pick a currently trending hip-hop/R&B sound in the TikTok app", "label": "hypothesis",
                "note": "No suitable climbing track in the licensed chart today."}
    if "music" in audio:
        return {"name": "Your voice + low background beat", "label": "AI-suggested",
                "note": "The breakouts mixed voice over quiet music; keep the music well under your voice."}
    return {"name": "Original audio (your voice)", "label": "AI-suggested", "note": "The breakouts were voice-led."}


CAPTION_LINES = {
    "videochat": "I was not ready for this one 😭", "interviews": "Their answer had me crying 😭",
    "rizz": "Did I cook or nah? 😭", "reactions": "Nah this is crazy 😭", "talking": "Story time, and yes this really happened",
    "relatable": "Tell me this isn't you 😭", "dance": "Had to hop on this one", "gta": "GTA RP is undefeated 😭",
    "streaming": "Chat could not believe it 😭", "lifestyle": "A day with me",
}


def _caption(cat: str, kws: list[str]) -> str:
    """Our own line (never another creator's text) + the strongest brand-fit search phrase for SEO."""
    line = CAPTION_LINES.get(cat, "You have to see this 😭")
    return f"{line} | {kws[0]}" if kws else line


def build(db) -> dict:
    now = dt.datetime.now(UTC)
    cats = seed.categories(db)
    prof = seed.profile(db)
    slots = seed.get_setting(db, "posting_slots_et") or ["16:00", "19:00"]
    feas = {k: float(c.get("feasibility", 0.7)) for k, c in cats.items()}
    feas.update(seed.get_setting(db, "feasibility") or {})

    from . import research
    videos = intel.own_video_table(db)
    perf = intel.category_performance(videos)
    timing = intel.posting_times(db, slots)
    kws = _related_keywords(db, cats, prof)
    climbers = intel.sound_climbers(db, limit=30)

    # 1-2. evidence pool + mandatory gate
    rows = db.scalars(select(BreakoutPost).where(BreakoutPost.observed_at >= now - dt.timedelta(days=EVIDENCE_DAYS),
                                                 BreakoutPost.outlier_score >= MIN_OUTLIER)).all()
    eligible, rejected, seen_vid = [], Counter(), set()
    for bp in sorted(rows, key=lambda r: -(r.outlier_score or 0)):
        if bp.video_id in seen_vid:
            continue
        if bp.posted_at and now - bp.posted_at > dt.timedelta(days=45):
            rejected["too old"] += 1
            continue
        raw = research.breakout_dict_raw(bp)
        a = fit.assess_post(raw, cats, prof, prefer=bp.query_key if bp.query_key in cats else None)
        if not a["eligible"]:
            rejected[a["blocked"] or ("no category match" if not a["category"] else "viewer mismatch")] += 1
            continue
        seen_vid.add(bp.video_id)
        d = research.breakout_dict(bp)
        an = bp.analysis or {}
        d["audio_mix"] = (an.get("audio") or {}).get("audio_mix") if isinstance(an.get("audio"), dict) else None
        d["execution"] = an.get("execution") if isinstance(an.get("execution"), dict) else {}
        d["contrast"] = an.get("contrast")
        eligible.append({"d": d, "fit": a, "cat": a["category"]})

    # 3-4. formats
    cands = []
    for members in _cluster(eligible):
        cat = members[0]["cat"]
        lead = members[0]["d"]
        creators = {m["d"]["handle"] for m in members}
        outs = [m["d"]["outlier_score"] for m in members if m["d"]["outlier_score"]]
        med_out = statistics.median(outs)
        strength = 0.7 * min(1.0, math.log10(max(med_out, 1)) / 2) + 0.3 * min(1.0, (len(creators) - 1) / 3)
        fit_v = statistics.mean(0.5 * m["fit"]["brand_fit"] + 0.5 * m["fit"]["viewer_fit"] for m in members)
        posted = [dt.datetime.fromisoformat(m["d"]["posted_at"]) for m in members if m["d"]["posted_at"]]
        newest = max(posted) if posted else None
        recency = max(0.1, min(1.0, 1 - (now - newest).days / EVIDENCE_DAYS)) if newest else 0.3
        small = statistics.mean(1.0 if (m["d"]["followers"] or 10**9) < 25_000 else 0.6 if (m["d"]["followers"] or 10**9) < 100_000
                                else 0.2 for m in members)
        own, own_label = intel.own_history_score(cat, perf)
        comps = {
            "breakout_strength": {"value": round(strength, 3), "weight": WEIGHTS["breakout_strength"], "label": "measured"},
            "fit": {"value": round(fit_v, 3), "weight": WEIGHTS["fit"], "label": "estimated"},
            "recency": {"value": round(recency, 3), "weight": WEIGHTS["recency"], "label": "measured" if newest else "missing"},
            "replicability": {"value": _replicability(members, feas.get(cat, 0.7)), "weight": WEIGHTS["replicability"],
                              "label": "estimated"},
            "small_creator": {"value": round(small, 3), "weight": WEIGHTS["small_creator"], "label": "measured"},
            "own_history": {"value": own if own is not None else 0.4, "weight": WEIGHTS["own_history"],
                            "label": own_label if own is not None else "missing"},
        }
        score = round(100 * sum(v["value"] * v["weight"] for v in comps.values()), 1)
        fresh_days = (now - newest).days if newest else None
        conf = ("high" if len(creators) >= 3 and fresh_days is not None and fresh_days <= 14 else
                "medium" if len(creators) >= 2 or med_out >= 10 else "low")
        cands.append({"cat": cat, "members": members, "lead": lead, "creators": creators, "score": score, "conf": conf,
                      "components": comps, "med_out": med_out, "newest": newest, "fresh_days": fresh_days})
    cands.sort(key=lambda x: -x["score"])

    picked, per_cat = [], Counter()
    for cnd in cands:
        if per_cat[cnd["cat"]] >= PER_CATEGORY:
            continue
        picked.append(cnd)
        per_cat[cnd["cat"]] += 1
        if len(picked) >= MAX_IDEAS:
            break

    # 5. speculative ideas only when research is thin (clearly labelled)
    speculative = []
    if len(picked) < 3:
        for cat in sorted(cats, key=lambda k: cats[k].get("priority", 2)):
            if per_cat[cat] or not kws.get(cat):
                continue
            speculative.append({"cat": cat, "keyword": kws[cat][0]})
            if len(speculative) >= min(2, 3 - len(picked)):
                break

    date_et = now.astimezone(ET).date()
    inputs = {
        "algorithm": VERSION, "own_videos": len(videos),
        "account_days": db.scalar(select(func.count()).select_from(AccountDaily)),
        "breakout_videos_considered": len(rows), "eligible_breakouts": len(eligible),
        "rejected": dict(rejected), "formats": len(cands), "researched_ideas": len(picked),
        "speculative_ideas": len(speculative),
        "last_research": _iso(db.scalar(select(func.max(BreakoutPost.observed_at)))),
        "last_search": _iso(db.scalar(select(func.max(SearchSnapshot.observed_at)))),
        "last_sounds": _iso(db.scalar(select(func.max(SoundSnapshot.observed_at)))),
        "last_hashtags": _iso(db.scalar(select(func.max(HashtagSnapshot.observed_at)))),
        "last_posts": _iso(db.scalar(select(func.max(OwnVideoSnapshot.confirmed_until)))),
        "researched_categories": sorted({b["cat"] for b in eligible}),
    }
    run = RadarRun(date_et=date_et, inputs=inputs, timing=_jsonable(timing), algorithm_version=VERSION)
    db.add(run)
    db.flush()
    rank = 0
    for cnd in picked:
        rank += 1
        _store_researched(db, run, rank, cnd, cats, kws, climbers, timing)
    for sp in speculative:
        rank += 1
        _store_speculative(db, run, rank, sp, cats, kws, timing)
    return {"run_id": run.id, "ideas": rank, "researched": len(picked), "speculative": len(speculative),
            "eligible_breakouts": len(eligible), "rejected": dict(rejected), "date_et": date_et.isoformat()}


def _store_researched(db, run, rank, cnd, cats, kws, climbers, timing) -> None:
    cat, c = cnd["cat"], cats[cnd["cat"]]
    label = c.get("label", cat)
    lead, members = cnd["lead"], cnd["members"]
    template = (lead.get("template") or "").strip()
    concept = _you(lead.get("concept")) or template.capitalize()
    durs = [m["d"]["duration_s"] for m in members if m["d"].get("duration_s")]
    dur = statistics.median(durs) if durs else None
    outs = sorted(m["d"]["outlier_score"] for m in members if m["d"]["outlier_score"])
    tiers = Counter("<5K" if (m["d"]["followers"] or 10**9) < 5_000 else "<25K" if (m["d"]["followers"] or 10**9) < 25_000
                    else "<100K" if (m["d"]["followers"] or 10**9) < 100_000 else "100K+" for m in members)
    aud = c.get("audience") or {}
    ages = aud.get("ages") or [18, 29]
    lead_fit = members[0]["fit"]
    aud_notes = sorted({r for m in members for r in m["fit"]["why"][1:]})
    why = [f"{label} is one of your core categories; the lead video " + (lead_fit["why"][0] if lead_fit["why"] else "fits it") + ".",
           f"Ideal viewer for {label}: {ages[0]}-{ages[1]}, {aud.get('gender', 'mixed')} audience, into "
           f"{', '.join((aud.get('interests') or [])[:3])}.",
           "Who watched the breakouts (vidIQ): " + ("; ".join(aud_notes) if aud_notes else "not stated") + "."]
    small_n = tiers.get("<5K", 0) + tiers.get("<25K", 0)
    if small_n:
        why.append(f"{small_n} of {len(members)} breakout(s) came from accounts under 25K followers, so the format, not an "
                   "existing fanbase, drove the views. That is what a growing account needs.")
    contrast = next((m["d"]["contrast"] for m in members if isinstance(m["d"].get("contrast"), dict)
                     and m["d"]["contrast"].get("available")), None)
    opportunity = (f"{len(members)} video(s) from {len(cnd['creators'])} creator(s) in the last {EVIDENCE_DAYS} days beat the "
                   f"creator's usual views by {outs[0]:g}x" + (f" to {outs[-1]:g}x" if len(outs) > 1 else "")
                   + f" (median {cnd['med_out']:g}x). Creator sizes: "
                   + ", ".join(f"{n} {t}" for t, n in tiers.most_common()) + ".")
    if contrast:
        opportunity += (f" Compared with that creator's ordinary posts (median {_short(contrast.get('ordinary_median_views'))} "
                        "views): " + ("; ".join(contrast.get("differences") or []) or "no clear length/caption difference") + ".")
    hv, ht, ha = lead.get("hook_visual"), lead.get("hook_text"), lead.get("hook_audio")
    hook = " ".join(filter(None, [f"Open on: {hv.rstrip('.')}." if hv else None,
                                  f"On-screen text in this style: \"{ht}\"." if ht else None,
                                  f"Audio from frame one: {ha.rstrip('.')}." if ha else None])) or None
    ex = lead.get("execution") or {}
    fmt_line = template or lead.get("style") or "see inspiration videos"
    if lead.get("style") and template and lead["style"].lower() not in template.lower():
        fmt_line += f" ({lead['style']})"
    steps = [f"Format: {fmt_line}."]
    if ex.get("pacing"):
        steps.append(f"Pacing: {ex['pacing']}" + (f"; visual changes: {ex['visual_changes']}" if ex.get("visual_changes") else "") + ".")
    if ex.get("text_overlays"):
        steps.append(f"Text on screen: {ex['text_overlays']}.")
    steps += PRODUCTION.get(cat, [])
    if lead.get("barrier"):
        steps.append(f"Heads-up: {lead['barrier'].rstrip('.')}.")
    dur_txt = None
    if dur:
        lo, hi = int(min(durs)), int(max(durs))
        dur_txt = f"About {max(7, int(round(dur / 5) * 5))}s" + (f" (the breakouts ran {lo}-{hi}s)" if hi > lo else "")
    cat_kws = kws.get(cat, [])[:5]
    newest = cnd["newest"]
    details = {
        "concept": concept, "template": template or None, "category_label": label, "why_fit": why,
        "opportunity": opportunity, "instructions": steps, "duration": dur_txt, "duration_s": dur,
        "caption": _caption(cat, cat_kws), "caption_label": "AI-suggested draft: run it through the Humanizer",
        "freshness": {"newest_breakout_posted": newest.isoformat() if newest else None,
                      "newest_age_days": cnd["fresh_days"],
                      "researched_at": max((m["d"]["observed_at"] for m in members), default=None)},
        "inspiration": [{"url": m["d"]["url"], "handle": m["d"]["handle"], "followers": m["d"]["followers"],
                         "views": m["d"]["views"], "outlier_score": m["d"]["outlier_score"],
                         "creator_median": m["d"]["creator_median"], "duration_s": m["d"]["duration_s"],
                         "posted_at": m["d"]["posted_at"], "concept": m["d"]["concept"]} for m in members[:5]],
        "pattern": len(cnd["creators"]) >= 2,
    }
    evidence = [{"text": f"@{m['d']['handle']} ({_short(m['d']['followers'])} followers): {_short(m['d']['views'])} views, "
                         f"{m['d']['outlier_score']:g}x their median of {_short(m['d']['creator_median'])}",
                 "label": "measured", "source": "vidIQ outlier search", "ref": m["d"]["url"], "kind": "comparable"}
                for m in members[:4]]
    evidence.append({"text": f"What the lead video is: {lead.get('concept')}", "label": "AI-suggested",
                     "source": "vidIQ video analysis"})
    evidence.append({"text": "Fit check: " + "; ".join(lead_fit["why"]), "label": "estimated", "source": "JSI brand/viewer gate"})
    evidence.append({"kind": "comparables", "items": [m["d"] | {"similarity": 1.0} for m in members[:4]]})
    db.add(RadarIdea(
        run_id=run.id, rank=rank, category=cat, kind="breakout_format", title=(concept or template)[:300],
        action=f"Make your own version of this {label.lower()} format: same structure, your personality and voice.",
        hook=hook, score=cnd["score"], confidence=cnd["conf"], components=cnd["components"], evidence=_jsonable(evidence),
        hashtags=_hashtags(db, cat, cats, members) + [{"tag": "#jaysociety", "posts": None, "views": None, "size": "brand"}],
        keywords=cat_kws or None, sound=_sound(cat, members, climbers), post_time_et=intel.suggested_slot(timing, rank - 1),
        evidence_level="researched", details=_jsonable(details)))


def _store_speculative(db, run, rank, sp, cats, kws, timing) -> None:
    cat, kw = sp["cat"], sp["keyword"]
    c = cats[cat]
    label = c.get("label", cat)
    details = {
        "concept": f"A {label.lower()} video built around \"{kw}\"", "category_label": label,
        "why_fit": [f"{label} is one of your core categories.",
                    f"People are searching \"{kw}\" on TikTok (a related search for this category's seed terms)."],
        "opportunity": "Speculative: no breakout video backs this yet. It fits your brand and is being searched, but there "
                       "is no proof the format performs. Treat it as a test.",
        "instructions": PRODUCTION.get(cat, []), "duration": None, "caption": kw[:1].upper() + kw[1:],
        "caption_label": "AI-suggested draft", "freshness": {"researched_at": None}, "inspiration": [],
        "ideal_viewer": c.get("audience"),
    }
    db.add(RadarIdea(
        run_id=run.id, rank=rank, category=cat, kind="speculative", title=details["concept"][:300],
        action=f"Optional test: say \"{kw}\" early and put it in the caption.", hook=None, score=0.0, confidence="low",
        components={"evidence": {"value": None, "weight": 1.0, "label": "missing"}},
        evidence=[{"text": f"\"{kw}\" appears in TikTok's related searches for your {label} seed terms",
                   "label": "measured", "source": "TikTok discovery_search"},
                  {"text": "Not backed by a breakout video yet: speculative.", "label": "hypothesis", "source": "JSI"}],
        hashtags=intel.hashtag_set(db, cat, c.get("seeds", []), n=3), keywords=kws.get(cat, [])[:5] or None, sound=None,
        post_time_et=intel.suggested_slot(timing, rank - 1), evidence_level="speculative", details=_jsonable(details)))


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
