"""Daily Content Radar (radar-4, Research Intelligence V4): few, original, on-brand ideas.

Three engines, kept apart:
  * Original Creator Discovery (primary evidence): small creators (<100K followers) whose own original video broke
    out. Only these videos can prove a format. jsi.classify decides what is original.
  * Influencer Intelligence: the watchlist's own videos (recurring formats, hooks, collabs). Context for the brief;
    their absolute views are never presented as a realistic expectation.
  * Cultural & Trend Intelligence: clip pages, reposted streamer moments, music edits, compilations. They show what
    the audience is talking about this week and feed the "trends that support it" part of a brief; never proof.
Every eligible video still passes the brand gate (jsi.fit) first.

An idea = an archetype from the concept library (jsi.concepts) that real original-creator breakouts match. It is
scored on ten separate dimensions, each labelled measured / estimated / inferred, or left out as unknown (an
unknown dimension is not counted as high or low; it lowers confidence instead). Diversity rules keep gaming from
dominating and the list short: at most `max_ideas`, at most `max_gaming_ideas` from GTA + stream highlights, one
idea per category unless a second one clears the bar on its own. No speculative filler.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import statistics
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from . import classify, concepts, feedback, fit, intel, seed, seo, targets
from .db import session_scope
from .models import (
    AccountDaily, BreakoutPost, CompetitorVideoSnapshot, Creator, HashtagSnapshot, OwnVideoSnapshot, RadarIdea, RadarRun,
    SearchSnapshot, SoundSnapshot,
)

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
VERSION = "radar-5"
EVIDENCE_DAYS = 30
MIN_OUTLIER = 3.0
SMALL = 100_000
GAMING = {"gta", "streaming"}
PER_CATEGORY = 2

WEIGHTS = {"brand_relevance": 0.12, "viewer_alignment": 0.12, "originality": 0.12, "personality": 0.14,
           "replicability": 0.10, "breakout_strength": 0.12, "trend_momentum": 0.06, "evidence_quality": 0.10,
           "feasibility": 0.04, "follower_conversion": 0.08}
NAMES = {"brand_relevance": "Brand relevance", "viewer_alignment": "Ideal-viewer alignment", "originality": "Originality",
         "personality": "Personality-driven", "replicability": "Replicable by a small creator",
         "breakout_strength": "Breakout strength", "trend_momentum": "Trend momentum", "evidence_quality": "Evidence quality",
         "feasibility": "Production feasibility", "follower_conversion": "Follower conversion (estimate)"}

US_WORDS = ("united states", "north america", "american", "usa", "u.s.")
YOUNG = ("gen z", "genz", "millennial", "young adult", "college", "20s", "18-")
KIDS = ("children", "kids", "parents", "moms", "preteen", "tween", "13-17")


def _short(n) -> str:
    if n is None:
        return "?"
    for d, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= d:
            return f"{n / d:.1f}".rstrip("0").rstrip(".") + suf
    return str(int(n))


def _text(d: dict) -> str:
    return f"{d.get('concept') or ''} {d.get('template') or ''} {d.get('style') or ''}".lower()


# ------------------------------------------------------------------------------- dimensions
def viewer_alignment(cat_cfg: dict, prof: dict, members: list[dict]) -> tuple[float, list[str]]:
    """Inferred affinity with the owner's ideal viewer. Never measured (we have no demographics for these videos) and
    never automatically perfect: the category's own audience must overlap the profile, and vidIQ's per-video note
    ("Gen Z, US") only nudges the value, because it is an inference too."""
    lo, hi = (prof.get("age_range") or [18, 29])[:2]
    aud = cat_cfg.get("audience") or {}
    a_lo, a_hi = (aud.get("ages") or [lo, hi])[:2]
    overlap = max(0, min(hi, a_hi) - max(lo, a_lo) + 1) / max(1, hi - lo + 1)
    want = seo.vocab(prof.get("interests") or [])
    have = aud.get("interests") or []
    inter = (sum(1 for i in have if seo.vocab(i) & want) / len(have)) if have else 0.5
    notes, vs = [], []
    for m in members:
        a = (m["raw"].get("analysis") or {}).get("audience") or {}
        if not isinstance(a, dict) or not a:
            continue
        reg = (a.get("culture_region") or "").lower()
        dem = (a.get("demographics") or "").lower()
        v = 0.5
        if any(w in reg for w in US_WORDS) or "english" in reg:
            v += 0.15
        if any(w in dem for w in YOUNG):
            v += 0.15
        if any(w in dem for w in KIDS):
            v -= 0.3
        vs.append(v)
    ai_fits = [float(m["ai"]["viewer_fit"]) for m in members if (m.get("ai") or {}).get("viewer_fit") is not None]
    vid = statistics.mean(vs) if vs else 0.5
    if ai_fits:  # both are inferences; the AI read (which knows the full profile) counts half
        vid = 0.5 * vid + 0.5 * statistics.mean(ai_fits)
        notes.append(f"AI reads the proof videos' fit with your ideal viewer at {statistics.mean(ai_fits):.2f} "
                     f"(average of {len(ai_fits)}; inferred)")
    if vs:
        notes.append(f"vidIQ infers a US / young-adult audience for {sum(1 for v in vs if v >= 0.75)} of {len(vs)} "
                     "proof videos (an inference, not measured demographics)")
    notes.append(f"{cat_cfg.get('label') or 'This category'}: audience {a_lo}-{a_hi} overlaps your {lo}-{hi} target by "
                 f"{round(overlap * 100)}%; {round(inter * 100)}% of its interests are in your profile")
    v = 0.4 * overlap + 0.35 * inter + 0.25 * vid
    return round(min(0.9, v), 3), notes


def _replicability(members: list[dict], feas: float) -> float:
    vals = []
    for m in members:
        e = (m["d"].get("effort") or "").lower()
        v = 0.95 if "hour" in e else 0.75 if "day" in e else 0.45 if "week" in e else feas
        if m["d"].get("barrier"):
            v -= 0.1
        if (m["d"].get("followers") or 0) < 25_000:
            v += 0.05  # a small account made it work
        vals.append(min(1.0, v))
    return round(max(0.1, min(1.0, 0.6 * statistics.mean(vals) + 0.4 * feas)), 3)


def _breakout(members: list[dict]) -> float:
    outs = [m["d"]["outlier_score"] for m in members if m["d"].get("outlier_score")]
    creators = {m["d"]["handle"] for m in members}
    med = statistics.median(outs) if outs else 1
    return round(0.7 * min(1.0, math.log10(max(med, 1)) / 2) + 0.3 * min(1.0, (len(creators) - 1) / 3), 3)


def _evidence_quality(members: list[dict], now: dt.datetime) -> float:
    creators = {m["d"]["handle"] for m in members}
    base = {1: 0.4, 2: 0.65}.get(len(creators), 0.85)
    posted = [m["posted"] for m in members if m["posted"]]
    fresh = bool(posted) and (now - max(posted)).days <= 14
    analysed = sum(1 for m in members if m["d"].get("concept")) / len(members)
    return round(min(1.0, base + (0.1 if fresh else 0) + 0.05 * analysed), 3)


def _trend(cat: str, pool: list[dict], related: dict, now: dt.datetime) -> tuple[float | None, list[str]]:
    """Momentum of the category this week: share of its breakouts (all engines) posted in the last 14 days, how many
    culture videos it has, and whether TikTok's related searches for it are live. Unknown without any of them."""
    vids = [p for p in pool if p["cat"] == cat and p["eligible"]]
    if not vids and not related.get(cat):
        return None, []
    fresh = [p for p in vids if p["posted"] and (now - p["posted"]).days <= 14]
    culture = [p for p in vids if p["c"]["engine"] == "culture"]
    share = len(fresh) / len(vids) if vids else 0.0
    v = 0.5 * share + 0.3 * min(1.0, len(culture) / 10) + 0.2 * (1.0 if related.get(cat) else 0.0)
    notes = [f"{len(fresh)} of {len(vids)} breakouts in this category were posted in the last 14 days"]
    return round(v, 3), notes


def _conversion(pers: float, arch: dict, members: list[dict]) -> float:
    """Estimate only: personality-led formats with a series hook convert viewers into followers more often."""
    small = statistics.mean(1.0 if (m["d"].get("followers") or SMALL) < 25_000 else 0.6 for m in members)
    series = 0.85 if arch.get("why_return") else 0.5
    return round(0.5 * pers + 0.3 * series + 0.2 * small, 3)


# ------------------------------------------------------------------------------- intelligence for briefs
NOT_TOPIC = seo.GENERIC_TAGS | {"gaming", "streamer", "streamers", "kick", "twitch", "music", "song", "rap", "dance",
                                "reaction", "reacts", "edit", "edits", "funnymoments", "funnyvideo", "gta", "dating",
                                "shorts", "gaming", "love"}


def culture_topics(pool: list[dict], known: list[str]) -> dict[str, list[dict]]:
    """What the culture engine says the audience is talking about, per category: repeated hashtags and famous names
    across reposts, music edits and compilations (at least 2 videos)."""
    by: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for p in pool:
        if p["c"]["engine"] != "culture" or not p["cat"]:
            continue
        topics = {re.sub(r"[^a-z0-9]", "", f) for f in p["c"]["famous"]}
        for t in seo.caption_tags(p["d"].get("caption")):
            if t not in NOT_TOPIC and not t.endswith(("clips", "clip", "core")) and len(t) > 3:
                topics.add(t)
        for t in topics:
            by[p["cat"]][t].append(p)
    out = {}
    for cat, ts in by.items():
        rows = [{"topic": t, "videos": len({x["d"]["video_id"] for x in vs}),
                 "best_outlier": max(x["d"]["outlier_score"] or 0 for x in vs),
                 "examples": [x["d"]["url"] for x in sorted(vs, key=lambda x: -(x["d"]["outlier_score"] or 0))[:2]],
                 "famous": t in known}
                for t, vs in ts.items()]
        rows = [r for r in rows if r["videos"] >= 2]
        rows = [r for r in rows if not any(o is not r and o["topic"] != r["topic"] and o["topic"].startswith(r["topic"])
                                           and o["videos"] >= r["videos"] for o in rows)]  # "flight" inside "flightreacts"
        rows.sort(key=lambda r: (-r["videos"], -r["best_outlier"]))
        out[cat] = rows[:4]
    return out


def influencer_patterns(db, cats: dict, watch: dict[str, str], now: dt.datetime) -> dict[str, list[dict]]:
    """Watchlist creators' own recent videos that touch a category and did at least as well as that creator's own
    recent median (a weak or off-topic post is not evidence of anything)."""
    if not watch:
        return {}
    from . import influencers
    # only the creators' own posts (their profile, URL on their handle); never clip pages about them
    by_creator = influencers.latest_rows(db, list(watch), days=45)
    out: dict[str, list[dict]] = defaultdict(list)
    for h, vs in by_creator.items():
        views = [v.views for v in vs if v.views]
        med = statistics.median(views) if views else None
        for v in vs:
            # context only from videos that beat the creator's own normal; photo posts are stream announcements
            if not (med and v.views and v.views >= med) or "/photo/" in (v.url or ""):
                continue
            text = fit.norm(v.caption)
            for key, c in cats.items():
                if any(fit._has(text, t) for t in c.get("include_terms", [])):
                    out[key].append({"creator": watch.get(h, h), "handle": h, "caption": (v.caption or "")[:120],
                                     "views": v.views, "creator_median": med, "url": v.url,
                                     "vs_median": round(v.views / med, 2) if med and v.views else None})
    for k in out:
        out[k].sort(key=lambda x: -(x["vs_median"] or 0))
        out[k] = out[k][:3]
    return dict(out)


def _related(db, cats: dict, prof: dict, now: dt.datetime) -> dict[str, list[str]]:
    seed_to_cat = {s.lower(): k for k, c in cats.items() for s in c.get("seeds", [])}
    out: dict[str, list[str]] = {k: [] for k in cats}
    for s in db.scalars(select(SearchSnapshot).where(SearchSnapshot.kind == "related",
                                                     SearchSnapshot.observed_at >= now - dt.timedelta(days=7))
                        .order_by(SearchSnapshot.observed_at.desc())):
        cat = seed_to_cat.get((s.seed or "").lower())
        if not cat:
            continue
        for kw in s.keywords or []:
            a = fit.assess_phrase(kw, cats, prof, prefer=cat)
            if a["eligible"] and a["category"] == cat and kw.lower() not in [x.lower() for x in out[cat]]:
                out[cat].append(kw)
    return out


def _sound(cat: str, arch: dict, climbers: list[dict]) -> dict:
    if cat == "dance":
        good = [s for s in climbers if (s.get("momentum") or 0) > 0 and any(
            g in " ".join(s.get("genres") or []).lower() for g in ("hip", "rap", "r&b", "rnb", "trap"))]
        if good:
            s = good[0]
            return {"id": s["id"], "name": s["name"], "artist": s["artist"], "rank": s["rank"], "label": "measured",
                    "note": "Climbing on TikTok's Commercial Music Library chart (licensed for business accounts)."}
    return {"name": arch.get("sound") or "Original audio (your voice)", "label": "AI-suggested",
            "note": "Your voice carries this format; keep any music well under it."}


# ------------------------------------------------------------------------------- build
def gather(db, now: dt.datetime | None = None) -> dict:
    """Gate + classify every cached research result. Shared by the radar and the research audit."""
    now = now or dt.datetime.now(UTC)
    from . import research
    rows = db.scalars(select(BreakoutPost).where(BreakoutPost.observed_at >= now - dt.timedelta(days=EVIDENCE_DAYS),
                                                 BreakoutPost.outlier_score >= MIN_OUTLIER)).all()
    watch = {c.handle.lower(): (c.label or c.handle) for c in db.scalars(select(Creator).where(Creator.active.is_(True)))}
    items = [(research.breakout_dict_raw(bp) | {"_ai": bp.ai}, research.breakout_dict(bp), bp.query_key, bp.posted_at)
             for bp in rows]
    return gather_items(items, seed.categories(db), seed.profile(db), watch, now) | {"rows": len(rows)}


def gather_items(items, cats: dict, prof: dict, watch: dict[str, str], now: dt.datetime) -> dict:
    """items: (raw, display dict, searched category, posted_at). Pure, so cached exports can be re-scored offline."""
    known = sorted(set(prof.get("known_creators") or []) | set(classify.KNOWN_CREATORS) | set(watch)
                   | {v.lower() for v in watch.values()})
    pool, rejected, seen = [], Counter(), set()
    for raw, d, qk, posted in sorted(items, key=lambda x: -(x[1].get("outlier_score") or 0)):
        if d["video_id"] in seen:
            rejected["duplicate"] += 1
            continue
        seen.add(d["video_id"])
        if posted and now - posted > dt.timedelta(days=45):
            rejected["too old"] += 1
            continue
        a = fit.assess_post(raw, cats, prof, prefer=qk if qk in cats else None)
        c = classify.merge_ai(classify.classify(raw, known, set(watch)), raw.get("_ai"))
        item = {"d": d, "raw": raw, "fit": a, "cat": a["category"], "c": c, "posted": posted, "eligible": a["eligible"],
                "search": qk, "ai": raw.get("_ai")}
        if not a["eligible"]:
            key = a["blocked"] or ("no category match" if not a["category"] else "viewer mismatch")
            item["reason"] = f"{a['blocked']}: {a['blocked_term']}" if a["blocked"] else key
            rejected[key] += 1
        pool.append(item)
    return {"cats": cats, "prof": prof, "watch": watch, "known": known, "pool": pool, "rejected": dict(rejected),
            "rows": len(items)}


def candidates(g: dict, related: dict, now: dt.datetime) -> list[dict]:
    pool = [p for p in g["pool"] if p["eligible"]]
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for p in pool:
        if not is_proof(p):
            continue
        arch, _hits = concepts.match(p["cat"], _text(p["d"]))
        if arch:
            groups[(p["cat"], arch["key"])].append(p)
    out = []
    for (cat, key), members in groups.items():
        arch = next(a for a in concepts.LIBRARY[cat] if a["key"] == key)
        out.append(score_group(cat, arch, members, g, related, now))
    out.sort(key=lambda x: -x["score"])
    return out


def is_proof(p: dict) -> bool:
    """Only small creators' own original videos can prove a format."""
    return p["eligible"] and p["c"]["engine"] == "original" and (p["d"].get("followers") or 0) < SMALL


def score_group(cat: str, arch: dict, members: list[dict], g: dict, related: dict, now: dt.datetime) -> dict:
    """The ten scoring dimensions for one format backed by `members` (shared by library and AI concepts)."""
    cats, prof = g["cats"], g["prof"]
    feas = float(cats[cat].get("feasibility", 0.7))
    members = sorted(members, key=lambda m: -(m["d"]["outlier_score"] or 0))
    creators = {m["d"]["handle"] for m in members}
    vfit, vnotes = viewer_alignment(cats[cat], prof, members)
    orig = statistics.mean(classify.originality(m["c"]["type"]) for m in members)
    pers = statistics.mean(classify.personality(m["c"]["type"], cat) for m in members)
    trend, tnotes = _trend(cat, g["pool"], related, now)
    comps = {
        "brand_relevance": (min(0.95, statistics.mean(m["fit"]["brand_fit"] for m in members)), "estimated"),
        "viewer_alignment": (vfit, "inferred"),
        "originality": (orig, "estimated"),
        "personality": (pers, "estimated"),
        "replicability": (_replicability(members, feas), "estimated"),
        "breakout_strength": (_breakout(members), "measured"),
        "trend_momentum": (trend, "measured" if trend is not None else "unknown"),
        "evidence_quality": (_evidence_quality(members, now), "measured"),
        "feasibility": (feas, "estimated"),
        "follower_conversion": (_conversion(pers, arch, members), "estimated"),
    }
    components = {k: {"value": None if v is None else round(v, 3), "weight": WEIGHTS[k], "label": lab}
                  for k, (v, lab) in comps.items()}
    known_w = sum(c["weight"] for c in components.values() if c["value"] is not None)
    score = round(100 * sum(c["value"] * c["weight"] for c in components.values() if c["value"] is not None) / known_w, 1)
    posted = [m["posted"] for m in members if m["posted"]]
    newest = max(posted) if posted else None
    fresh_days = (now - newest).days if newest else None
    outs = [m["d"]["outlier_score"] for m in members if m["d"]["outlier_score"]] or [0]
    conf = ("high" if len(creators) >= 3 and fresh_days is not None and fresh_days <= 14
            and components["evidence_quality"]["value"] >= 0.8 else
            "medium" if len(creators) >= 2 or (max(outs) >= 20 and fresh_days is not None and fresh_days <= 14) else "low")
    if 1 - known_w > 0.15 and conf != "low":
        conf = {"high": "medium", "medium": "low"}[conf]
    return {"cat": cat, "arch": arch, "members": members, "creators": creators, "score": score, "conf": conf,
            "components": components, "newest": newest, "fresh_days": fresh_days, "viewer_notes": vnotes,
            "trend_notes": tnotes, "related": related.get(cat, [])}


def _fill(v: dict, t: dict) -> dict:
    """Variant text with the target's specifics filled in."""
    vals = {"subject": t["short"], "views": _short(t["views"]), "handle": t["handle"], "what": t["what"], "url": t["url"]}
    out = dict(v)
    for k in ("title", "record", "hook"):
        if v.get(f"{k}_t"):
            out[k] = v[f"{k}_t"].format(**vals)
    kw, tags = targets.KIND_SEO.get(t["kind"], (None, None))
    if kw:
        out["keywords"], out["tags"] = kw, tags
    return out


def specify(cands: list[dict], pool: list[dict], now: dt.datetime, date_key: str, eff: dict | None = None) -> None:
    """Pick each candidate's variant (rotated by date), attach a specific reaction target where the format needs one,
    and apply the owner's feedback. Sets cnd['variant'], cnd['target'], cnd['hold'] (a reason, or None)."""
    eff = eff or feedback.effects([], now)
    used: set[str] = set()
    tlist = targets.candidates(pool, now)
    for c in sorted(cands, key=lambda x: -x["score"]):
        arch = c["arch"]
        c["hold"], c["target"], c["feedback_applied"] = None, None, []
        order = sorted(arch["variants"], key=lambda v: v is not concepts.variant(arch, date_key))  # today's first
        order = [v for v in order if v["title"].strip().lower() not in eff["done_titles"]]
        if (c["cat"], arch["key"]) in eff["done_formats"] and not order:
            c["hold"] = "you marked this format as already done"
        if not order:
            c["hold"] = c["hold"] or "you marked every version of this format as already done"
            c["variant"] = arch["variants"][0]
            continue
        if arch.get("needs_target"):
            pick_v = pick_t = None
            for v in order:
                t = next((t for t in tlist if t["kind"] in v.get("target_kinds", []) and t["url"] not in used), None)
                if t:
                    pick_v, pick_t = v, targets.describe(t)
                    break
            if not pick_t:
                c["hold"] = "no fresh, specific video to react to in the research (a generic reaction idea is filler)"
                c["variant"] = order[0]
                continue
            filled = _fill(pick_v, pick_t)
            if filled["title"].strip().lower() in eff["done_titles"]:
                c["hold"] = "you already did this one"
            used.add(pick_t["url"])
            c["variant"], c["target"] = filled, pick_t
        else:
            c["variant"] = order[0]
        new, notes = feedback.adjust(c["score"], c["cat"], arch["key"], eff)
        if notes:
            c["score_before_feedback"], c["score"], c["feedback_applied"] = c["score"], new, notes
        if (c["cat"], arch["key"]) in eff["wrong_audience"] and c["conf"] == "high":
            c["conf"] = "medium"
            c["feedback_applied"].append("confidence lowered: you said this format reached the wrong audience")
    cands.sort(key=lambda x: -x["score"])


def pick(cands: list[dict], prefs: dict, month: int, ai_mode: str = "compare", ai_slots: int = 2
         ) -> tuple[list[dict], list[dict]]:
    """Diversity + quality bar. Returns (picked, held back with the reason).

    ai_mode "compare": AI concepts and library ideas are shown side by side; AI concepts take at most `ai_slots`
    of the list (at least one when any passed validation) so the owner's feedback can compare the two sources.
    ai_mode "full" (after the AI's ideas are validated by that feedback): no source limit, best ideas win."""
    max_ideas = int(prefs.get("max_ideas", 5))
    max_gaming = int(prefs.get("max_gaming_ideas", 1))
    min_orig = float(prefs.get("min_originality", 0.6))
    min_score = float(prefs.get("min_score", 70))
    picked, held, ok, per_cat, gaming = [], [], [], Counter(), 0
    for c in cands:
        why = None
        if c.get("hold"):
            why = c["hold"]
        elif not concepts.in_season(c["arch"], month):
            why = "out of season"
        elif c["components"]["originality"]["value"] < min_orig:
            why = f"originality below {min_orig:g}"
        elif c["components"]["personality"]["value"] < 0.6:
            why = "not personality-driven enough"
        elif c["score"] < min_score:
            why = f"score below {min_score:g}"
        (held.append({**c, "why": why}) if why else ok.append(c))
    used_targets: set[str] = set()
    for second_round in (False, True):
        for c in ok:
            if any(c is p for p in picked) or len(picked) >= max_ideas:
                continue
            if c.get("target") and c["target"]["url"] in used_targets:
                continue  # two reactions to the same clip is one idea
            if per_cat[c["cat"]] >= (PER_CATEGORY if second_round else 1):
                continue
            if second_round and c["score"] < min_score + 10:
                continue  # a second idea from the same category must clear a higher bar
            if c["cat"] in GAMING and gaming >= max_gaming:
                continue
            if ai_mode != "full" and c.get("source") == "ai" and sum(p.get("source") == "ai" for p in picked) >= ai_slots:
                continue
            picked.append(c)
            if c.get("target"):
                used_targets.add(c["target"]["url"])
            per_cat[c["cat"]] += 1
            gaming += c["cat"] in GAMING
    # compare mode: make sure at least one validated AI concept is shown next to the library ideas (it may take a
    # free slot past the per-category limit, never past max ideas, the gaming cap or a clip already used)
    bumped = None
    if ai_mode != "full" and not any(p.get("source") == "ai" for p in picked):
        for c in ok:
            if c.get("source") != "ai" or any(c is p for p in picked):
                continue
            if (c.get("target") and c["target"]["url"] in used_targets) or (c["cat"] in GAMING and gaming >= max_gaming):
                continue
            if len(picked) >= max_ideas:  # the list is full: the lowest library idea makes room for the comparison
                bumped = min(picked, key=lambda x: x["score"])
                picked.remove(bumped)
            c["trial"] = True
            picked.append(c)
            break
    for c in ok:
        if c is bumped:
            held.append({**c, "why": "made room for one AI concept so the two sources can be compared (compare mode)"})
            continue
        if not any(c is p for p in picked):
            same = c.get("target") and c["target"]["url"] in used_targets
            held.append({**c, "why": "same clip as a higher-ranked idea" if same else
                         "diversity limit (one per category unless it clears a higher bar, gaming cap, max ideas)"})
    picked.sort(key=lambda x: -x["score"])
    return picked, held


def build(db, ai_result: dict | None = None, g: dict | None = None, now: dt.datetime | None = None,
          ai_mode: str = "compare", ai_slots: int = 2) -> dict:
    now = now or dt.datetime.now(UTC)
    g = g or gather(db, now)
    cats, prof = g["cats"], g["prof"]
    slots = seed.get_setting(db, "posting_slots_et") or ["16:00", "19:00"]
    timing = intel.posting_times(db, slots)
    videos = intel.own_video_table(db)
    climbers = intel.sound_climbers(db, limit=30)
    cands = candidates(g, _related(db, cats, prof, now), now)
    eff = feedback.effects(feedback.active_rows(db, now), now)
    date_key = now.astimezone(ET).date().isoformat()
    specify(cands, g["pool"], now, date_key, eff)
    if ai_result and ai_result.get("candidates"):
        lib_titles = {c["variant"]["title"].strip().lower() for c in cands}
        cands = sorted(cands + [c for c in ai_result["candidates"]
                                if c["variant"]["title"].strip().lower() not in lib_titles], key=lambda x: -x["score"])
    picked, held = pick(cands, prof.get("content_preferences") or {}, now.astimezone(ET).month, ai_mode, ai_slots)
    topics = culture_topics(g["pool"], g["known"])
    infl = influencer_patterns(db, cats, g["watch"], now)

    eligible = [p for p in g["pool"] if p["eligible"]]
    engines = Counter(p["c"]["engine"] for p in eligible)
    date_et = now.astimezone(ET).date()
    inputs = {
        "algorithm": VERSION, "own_videos": len(videos),
        "account_days": db.scalar(select(func.count()).select_from(AccountDaily)),
        "breakout_videos_considered": g["rows"], "eligible_breakouts": len(eligible), "rejected": g["rejected"],
        "engines": dict(engines), "types": dict(Counter(p["c"]["type"] for p in eligible)),
        "original_creators": len({p["d"]["handle"] for p in eligible if p["c"]["engine"] == "original"}),
        "formats": len(cands), "researched_ideas": len(picked), "speculative_ideas": 0,
        "held_back": [{"category": h["cat"], "format": h["arch"]["key"], "score": h["score"], "why": h["why"]} for h in held],
        "last_research": _iso(db.scalar(select(func.max(BreakoutPost.observed_at)))),
        "last_search": _iso(db.scalar(select(func.max(SearchSnapshot.observed_at)))),
        "last_sounds": _iso(db.scalar(select(func.max(SoundSnapshot.observed_at)))),
        "last_hashtags": _iso(db.scalar(select(func.max(HashtagSnapshot.observed_at)))),
        "last_posts": _iso(db.scalar(select(func.max(OwnVideoSnapshot.confirmed_until)))),
        "researched_categories": sorted({p["cat"] for p in eligible}),
        "categories_with_original_proof": sorted({c["cat"] for c in cands}),
        "ai": None if ai_result is None else {k: ai_result.get(k) for k in ("ok", "model", "usd", "error", "rejected", "note")}
        | {"kept": len(ai_result.get("candidates") or []), "mode": ai_mode,
           "picked": sum(1 for c in picked if c.get("source") == "ai")},
        "feedback": {"votes_used": sum(sum(v.values()) for v in eff["votes"].values()),
                     "formats": {f"{k[0]}/{k[1]}": v for k, v in eff["format"].items()}},
    }
    run = RadarRun(date_et=date_et, inputs=inputs, timing=_jsonable(timing), algorithm_version=VERSION)
    db.add(run)
    db.flush()
    for rank, cnd in enumerate(picked, 1):
        db.add(_idea(run, rank, cnd, g, topics.get(cnd["cat"], []), infl.get(cnd["cat"], []), climbers, timing,
                     date_key))
    return {"run_id": run.id, "ideas": len(picked), "researched": len(picked), "speculative": 0,
            "eligible_breakouts": len(eligible), "rejected": g["rejected"], "engines": dict(engines),
            "held_back": len(held), "date_et": date_et.isoformat()}


def brief(cnd: dict, g: dict, topics: list[dict], infl: list[dict], date_key: str) -> dict:
    """Everything the owner needs to make the video (pure: used by the radar and by offline acceptance tests)."""
    cat, arch, members = cnd["cat"], cnd["arch"], cnd["members"]
    c = g["cats"][cat]
    v = cnd.get("variant") or concepts.variant(arch, date_key)
    known = g["known"]
    idea_text = " ".join([v["title"], v["record"], v["hook"], " ".join(v["steps"]), v["caption"], c.get("label", ""),
                          " ".join(v.get("keywords", []))])
    tgt = cnd.get("target")
    if tgt:  # the clip being reacted to is part of what this video is about
        idea_text += f" {tgt.get('subject') or ''} {tgt.get('caption') or ''}"
    idea_vocab = seo.vocab(idea_text, c.get("include_terms", []), c.get("seeds", []), v.get("tags", []))
    # hashtags: the library's core tags + complete tags the proof videos used; every one must be about this video
    cand = [{"tag": f"#{t}", "posts": None, "views": None, "size": "core (AI-suggested)"} for t in v.get("tags", [])]
    used = Counter(t for m in members for t in seo.caption_tags(m["d"].get("caption")))
    cand += [{"tag": f"#{t}", "posts": None, "views": None, "size": f"used by {n} proof video(s)"}
             for t, n in used.most_common(10)]
    if tgt:
        cand += [{"tag": f"#{t}", "posts": None, "views": None, "size": "used by the clip you react to"}
                 for t in seo.caption_tags(tgt.get("caption"))[:5]]
    cand.append({"tag": "#jaysociety", "posts": None, "views": None, "size": "brand"})
    trunc = set().union(*(seo.truncated_tags(m["d"].get("caption")) for m in members))
    tags, dropped_tags = seo.clean_hashtags(cand, idea_text, idea_vocab, known, trunc)
    # keywords are judged against the idea itself only, not the whole category's vocabulary
    kw_text = " ".join([v["title"], " ".join(v.get("keywords", []))])
    kw_vocab = seo.vocab(kw_text, v.get("tags", []))
    kw_measured, dropped_kw = seo.clean_keywords(cnd.get("related", []), idea_text, kw_vocab, known)
    kw_ai, dropped_ai = seo.clean_keywords([k for k in v.get("keywords", []) if k.lower() not in
                                            (x.lower() for x in kw_measured)], idea_text, kw_vocab, known)
    dropped_kw += dropped_ai
    keywords = ([{"keyword": k, "label": "measured", "source": "TikTok related search"} for k in kw_measured]
                + [{"keyword": k, "label": "AI-suggested", "source": "concept library"} for k in kw_ai])[:4]
    durs = [m["d"]["duration_s"] for m in members if m["d"].get("duration_s")]
    # the format's length (library), kept inside what the proof videos actually ran
    dur = arch.get("duration_s") or 30
    if durs:
        dur = int(min(max(dur, min(durs)), max(durs)))
    tiers = Counter("<5K" if (m["d"]["followers"] or 0) < 5_000 else "5-25K" if (m["d"]["followers"] or 0) < 25_000
                    else "25-100K" for m in members)
    outs = sorted(m["d"]["outlier_score"] for m in members if m["d"]["outlier_score"])
    proof = [{"url": m["d"]["url"], "handle": m["d"]["handle"], "followers": m["d"]["followers"], "views": m["d"]["views"],
              "outlier_score": m["d"]["outlier_score"], "creator_median": m["d"]["creator_median"],
              "duration_s": m["d"]["duration_s"], "posted_at": m["d"]["posted_at"], "concept": m["d"]["concept"],
              "type": m["c"]["label"], "engine": "original", "decided_by": m["c"].get("decided_by"),
              "ai": ({k: m["ai"].get(k) for k in ("humor", "mechanism", "context")} if m.get("ai") else None)}
             for m in members[:5]]
    trend = []
    if topics:
        trend.append({"text": "What this audience is clipping and reposting in this category right now: " + "; ".join(
            f"{t['topic']} ({t['videos']} videos, best {t['best_outlier']:g}x)" for t in topics[:3])
            + ". Use as talking points or reaction material, not as a format to copy.",
            "examples": list(dict.fromkeys(u for t in topics[:3] for u in t["examples"][:1])), "label": "culture signal"})
    trend += [{"text": n, "label": "measured"} for n in cnd["trend_notes"]]
    if kw_measured:
        trend.append({"text": "People are searching: " + ", ".join(kw_measured[:3]), "label": "measured"})
    infl_rows = [{"text": f"{x['creator']}: \"{x['caption'][:80]}\" {_short(x['views'])} views"
                          + (f" ({x['vs_median']:g}x their own recent median)" if x.get("vs_median") else ""),
                  "url": x["url"], "label": "influencer context"} for x in infl[:2]]
    aud = c.get("audience") or {}
    why_fit = [f"{c.get('label', cat)} is one of your categories (research weight {c.get('research_weight', '?')}%).",
               arch["why_audience"], *cnd["viewer_notes"]]
    opportunity = (f"{len(members)} original video(s) from {len(cnd['creators'])} small creator(s) "
                   f"({', '.join(f'{n} at {t}' for t, n in tiers.most_common())} followers) beat their usual views by "
                   f"{outs[0]:g}x" + (f" to {outs[-1]:g}x" if len(outs) > 1 else "") + f" in the last {EVIDENCE_DAYS} "
                   "days. These are the creators' own videos, not reposted clips.")
    return {
        "concept": v["title"], "category_label": c.get("label", cat), "format": arch["key"], "variant": v["title"],
        "target": cnd.get("target"), "beats": v.get("beats") or [], "differs": v.get("differs"),
        "feedback_applied": cnd.get("feedback_applied") or [], "score_before_feedback": cnd.get("score_before_feedback"),
        "source": cnd.get("source") or "library", "trial": bool(cnd.get("trial")),
        "source_label": ("AI concept (Claude), checked against the research" if cnd.get("source") == "ai"
                         else "Concept library, matched to the research"),
        "record": v["record"], "instructions": v["steps"], "entertainment": arch["entertainment"],
        "why_audience": arch["why_audience"], "why_return": arch["why_return"], "why_fit": why_fit,
        "opportunity": opportunity, "inspiration": proof, "trend_evidence": trend, "influencer_patterns": infl_rows,
        "hook": v["hook"], "duration": f"About {dur}s" + (f" (proof videos ran {int(min(durs))}-{int(max(durs))}s)"
                                                            if durs and max(durs) > min(durs) else ""),
        "duration_s": dur, "caption": v["caption"], "caption_label": "AI-suggested draft: run it through the Humanizer",
        "hashtags": tags, "keywords": keywords, "seo_removed": dropped_tags + dropped_kw,
        "pattern": len(cnd["creators"]) >= 2,
        "ideal_viewer": {"ages": aud.get("ages"), "gender": aud.get("gender"), "basis": "inferred"},
        "freshness": {"newest_breakout_posted": cnd["newest"].isoformat() if cnd["newest"] else None,
                      "newest_age_days": cnd["fresh_days"],
                      "researched_at": max((m["d"]["observed_at"] for m in members), default=None)},
    }


def _idea(run, rank, cnd, g, topics, infl, climbers, timing, date_key) -> RadarIdea:
    b = brief(cnd, g, topics, infl, date_key)
    slot = intel.suggested_slot(timing, rank - 1)
    b["post_time"] = intel.slot_evidence(timing, slot)
    if b.get("target"):
        b["inspiration_note"] = "The proof videos show the format works for small creators; the target is only the material."
    evidence = [{"text": f"@{p['handle']} ({_short(p['followers'])} followers, {p['type']}): {_short(p['views'])} views, "
                         f"{p['outlier_score']:g}x their median of {_short(p['creator_median'])}",
                 "label": "measured", "source": "vidIQ outlier search", "ref": p["url"], "kind": "comparable"}
                for p in b["inspiration"][:4]]
    evidence += [{"text": t["text"], "label": "estimated" if t["label"] == "culture signal" else t["label"],
                  "source": "culture & trend engine"} for t in b["trend_evidence"]]
    evidence += [{"text": x["text"], "label": "measured", "source": "influencer intelligence (not a target)", "ref": x["url"]}
                 for x in b["influencer_patterns"]]
    return RadarIdea(
        run_id=run.id, rank=rank, category=cnd["cat"], kind="ai_concept" if cnd.get("source") == "ai" else "original_format", title=b["concept"][:300],
        action=b["record"], hook=b["hook"], score=cnd["score"], confidence=cnd["conf"], components=cnd["components"],
        evidence=_jsonable(evidence), hashtags=b["hashtags"], keywords=[k["keyword"] for k in b["keywords"]] or None,
        sound=_sound(cnd["cat"], cnd["arch"], climbers), post_time_et=slot,
        evidence_level="researched", details=_jsonable(b))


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
    """Library ideas always. With the AI layer on: read new research first, add AI concepts (validated by the math),
    pick in compare or full mode (owner feedback decides when the AI is validated), then give every idea an AI read."""
    from . import ai, ai_tasks, influencers
    with session_scope() as db:
        on, why = ai.available(db)
    if not on:
        with session_scope() as db:
            res = build(db)
        return res | {"ai": why}
    reads = await ai_tasks.classify_research(session_scope)
    now = dt.datetime.now(UTC)
    with session_scope() as db:
        m = ai_tasks.mode(db)
        g = gather(db, now)
        related = _related(db, g["cats"], g["prof"], now)
        eff = feedback.effects(feedback.active_rows(db, now), now)
        prefs = g["prof"].get("content_preferences") or {}
        infl = [{"creator": p["label_name"], "facts": p["facts"], "takeaway": p.get("takeaway")}
                for p in influencers.all_profiles(db)]
    ai_result = await ai.concepts_for_today(g, related, now, eff, prefs, session_scope, infl)
    with session_scope() as db:
        res = build(db, ai_result=ai_result, g=g, now=now, ai_mode=m["effective"], ai_slots=m["compare_ai_slots"])
    enr = await ai_tasks.enrich_run(session_scope, res["run_id"], m["effective"])
    return res | {"ai": {k: ai_result.get(k) for k in ("ok", "usd", "error")} | {
        "mode": m["effective"], "research_reads": reads.get("videos"), "enriched": enr.get("ideas"),
        "enrich_error": enr.get("error")}}
