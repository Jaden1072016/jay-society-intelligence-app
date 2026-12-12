"""Algorithm research lab (Phase 7) and post-performance analytics (Phase 4).

Metric: views_index = a post's views / median views of the 10 posts before it (estimated). This
controls for account growth. Experiments compare arms by median index with a bootstrap 90% interval
on the difference; nothing is called a winner until both arms have enough posts and the interval
excludes zero. Attribution looks at where views come from (TikTok impression sources, measured).
"""
from __future__ import annotations

import datetime as dt
import random
import statistics
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import intel
from .models import Experiment

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc

SYSTEM_EXPERIMENTS = [
    {"key": "slot_1pm_4pm_7pm", "title": "1 PM vs 4 PM vs 7 PM ET posting", "variable": "post_hour_et",
     "hypothesis": "The follower-activity estimate says about 1 PM ET (one hour before your followers' peak). "
                   "The radar rotates ideas through 1, 4 and 7 PM so your own views decide which hour wins.",
     "arms": [{"key": "1pm", "label": "12-2 PM ET", "hours": [12, 13, 14]},
              {"key": "4pm", "label": "3-5 PM ET", "hours": [15, 16, 17]},
              {"key": "7pm", "label": "6-8 PM ET", "hours": [18, 19, 20]}]},
    {"key": "short_vs_long", "title": "Short (≤20 s) vs longer videos", "variable": "duration",
     "hypothesis": "Short videos get a higher views index because more people finish them.",
     "arms": [{"key": "short", "label": "≤ 20 s", "max": 20}, {"key": "long", "label": "> 20 s", "min": 20.01}]},
    {"key": "keyword_caption", "title": "Search keyword in caption vs not", "variable": "caption_keyword",
     "hypothesis": "Captions that contain a trending search keyword earn more Search views.",
     "arms": [{"key": "with", "label": "Has a tracked keyword"}, {"key": "without", "label": "No tracked keyword"}]},
]


RETIRED = {"slot_4pm_vs_7pm": "Replaced by the 1 PM vs 4 PM vs 7 PM test (it never tested the follower-activity hour)."}


def seed_experiments(db: Session) -> None:
    for e in db.scalars(select(Experiment).where(Experiment.key.in_(list(RETIRED)), Experiment.status != "archived")):
        e.status = "archived"
        e.result = {**(e.result or {}), "retired": RETIRED[e.key]}
    have = set(db.scalars(select(Experiment.key)))
    for e in SYSTEM_EXPERIMENTS:
        if e["key"] not in have:
            db.add(Experiment(key=e["key"], title=e["title"], hypothesis=e["hypothesis"], variable=e["variable"],
                              arms=e["arms"], metric="views_index", min_per_arm=5, status="running", source="system"))
    db.flush()


def indexed_videos(db: Session) -> list[dict]:
    vids = [v for v in intel.own_video_table(db) if v["create_time"] and v["views"] is not None and not v["zero_filled"]]
    vids.sort(key=lambda v: v["create_time"])
    out = []
    for i, v in enumerate(vids):
        prev = [p["views"] for p in vids[max(0, i - 10):i]]
        if len(prev) < 3:
            continue
        med = statistics.median(prev)
        if not med:
            continue
        out.append({**v, "views_index": round(v["views"] / med, 3), "baseline": med})
    return out


def _arm_of(exp: Experiment, v: dict, keywords: set[str]) -> str | None:
    for a in exp.arms:
        if exp.variable == "post_hour_et":
            if v["create_time"].astimezone(ET).hour in a.get("hours", []):
                return a["key"]
        elif exp.variable == "duration" and v.get("duration") is not None:
            if a.get("min", 0) <= v["duration"] <= a.get("max", 10_000):
                return a["key"]
        elif exp.variable == "caption_keyword":
            cap = intel._norm(v.get("caption") or "")
            has = any(k in cap for k in keywords if len(k) > 3)
            return "with" if has else "without"
        elif exp.variable == "category":
            if a["key"] in (v["categories"] or []):
                return a["key"]
    return None


def _boot_diff(a: list[float], b: list[float], n: int = 2000) -> tuple[float, float]:
    rng = random.Random(42)
    diffs = []
    for _ in range(n):
        ra = [a[rng.randrange(len(a))] for _ in a]
        rb = [b[rng.randrange(len(b))] for _ in b]
        diffs.append(statistics.median(rb) - statistics.median(ra))
    diffs.sort()
    return round(diffs[int(0.05 * n)], 3), round(diffs[int(0.95 * n) - 1], 3)


def evaluate(db: Session, exp: Experiment, vids: list[dict] | None = None) -> dict:
    vids = vids if vids is not None else indexed_videos(db)
    keywords = {intel._norm(k) for k in intel.keyword_history(db, days=60)}
    groups: dict[str, list[dict]] = {a["key"]: [] for a in exp.arms}
    for v in vids:
        k = _arm_of(exp, v, keywords)
        if k in groups:
            groups[k].append(v)
    arms = []
    for a in exp.arms:
        g = groups[a["key"]]
        idx = [x["views_index"] for x in g]
        arms.append({"key": a["key"], "label": a["label"], "n": len(g),
                     "median_index": round(statistics.median(idx), 3) if idx else None,
                     "median_completion": round(statistics.median([x["completion"] for x in g if x["completion"] is not None]), 3)
                     if any(x["completion"] is not None for x in g) else None,
                     "posts": [x["item_id"] for x in sorted(g, key=lambda x: -x["views_index"])[:5]]})
    res = {"arms": arms, "evaluated_at": dt.datetime.now(UTC).isoformat(), "label": "estimated",
           "posts_considered": len(vids)}
    if len(arms) >= 2 and all(a["n"] >= exp.min_per_arm for a in arms):
        # best arm by median vs every other arm; a winner must beat each of them (90% bootstrap interval > 0)
        best = max(arms, key=lambda a: a["median_index"])
        bvals = [x["views_index"] for x in groups[best["key"]]]
        cis = {}
        for a in arms:
            if a is not best:
                cis[a["key"]] = _boot_diff([x["views_index"] for x in groups[a["key"]]], bvals)
        res["diff_ci90"] = {k: list(v) for k, v in cis.items()}
        if all(lo > 0 for lo, _hi in cis.values()):
            res["verdict"], res["winner"] = f"{best['label']} wins", best["key"]
        else:
            res["verdict"] = "No clear difference yet"
    else:
        need = [f"{a['label']}: {max(0, exp.min_per_arm - a['n'])} more" for a in arms if a["n"] < exp.min_per_arm]
        res["verdict"] = "Collecting posts" + (f" ({'; '.join(need)})" if need else "")
    return res


def run_all(db: Session) -> list[dict]:
    seed_experiments(db)
    vids = indexed_videos(db)
    out = []
    for e in db.scalars(select(Experiment).where(Experiment.status.in_(("running", "concluded")))):
        e.result = evaluate(db, e, vids)
        e.updated_at = dt.datetime.now(UTC)
        out.append({"key": e.key, "verdict": e.result.get("verdict")})
    return out


def attribution(db: Session) -> dict:
    """Where views come from, and whether For You / Search share moves with performance."""
    vids = indexed_videos(db)
    rows = []
    for v in vids:
        src = {s["key"]: s["pct"] for s in (v["sources"] or []) if isinstance(s, dict)}
        if src:
            rows.append((v, src))
    if not rows:
        return {"posts": 0, "sources": [], "notes": ["No impression-source data yet."]}
    keys = sorted({k for _v, s in rows for k in s})
    summary = []
    for k in keys:
        shares = [s.get(k, 0.0) for _v, s in rows]
        idx = [v["views_index"] for v, _s in rows]
        corr = intel._pearson(shares, idx) if len(rows) >= 5 else None
        half = len(rows) // 2
        summary.append({"source": k, "median_share": round(statistics.median(shares), 4),
                        "early_share": round(statistics.mean(shares[:half]), 4) if half else None,
                        "recent_share": round(statistics.mean(shares[half:]), 4) if half else None,
                        "corr_with_views_index": corr})
    summary.sort(key=lambda r: -r["median_share"])
    notes = []
    fy = next((r for r in summary if "for you" in r["source"].lower() or r["source"].lower() in ("fyp", "for_you")), None)
    if fy and fy["corr_with_views_index"] is not None and fy["corr_with_views_index"] > 0.3:
        notes.append("Posts that get a bigger For You share also beat your baseline: distribution, not followers, drives your wins.")
    se = next((r for r in summary if "search" in r["source"].lower()), None)
    if se and se["recent_share"] is not None and se["early_share"] is not None and se["recent_share"] > se["early_share"]:
        notes.append("Search is a growing share of your views: keyword captions are worth keeping.")
    return {"posts": len(rows), "sources": summary, "notes": notes, "label": "measured shares, estimated correlations"}


def postmortem(db: Session, item_id: str) -> dict | None:
    vids = indexed_videos(db)
    v = next((x for x in vids if x["item_id"] == item_id), None)
    allv = intel.own_video_table(db)
    if v is None:
        v = next((x for x in allv if x["item_id"] == item_id), None)
        if v is None:
            return None
        v = {**v, "views_index": None, "baseline": None}
    comps = [x["completion"] for x in allv if x["completion"] is not None]
    med_comp = statistics.median(comps) if comps else None
    ret = v.get("retention") or []
    at3 = next((r["pct"] for r in ret if r.get("s") == 3), None)
    if at3 is not None and at3 > 1:
        at3 = at3 / 100
    src = [{"key": s["key"], "pct": (s.get("pct") or 0) / (100 if (s.get("pct") or 0) > 1 else 1)}
           for s in sorted((v.get("sources") or []), key=lambda s: -(s.get("pct") or 0))[:3]]
    lines = []
    if v["views_index"] is not None:
        lines.append(f"{v['views_index']:.1f}x your recent median ({int(v['baseline']):,} views)" if v["views_index"] >= 1
                     else f"{v['views_index']:.2f}x your recent median: below baseline")
    if v["completion"] is not None and med_comp:
        lines.append(f"Completion {v['completion']:.0%} vs your usual {med_comp:.0%}")
    if at3 is not None:
        lines.append(f"{at3:.0%} still watching at 3 seconds" + (" (hook lost people early)" if at3 < 0.6 else ""))
    if src:
        lines.append("Views came mostly from " + ", ".join(f"{s['key']} {s['pct']:.0%}" for s in src))
    if v.get("views") and v.get("new_followers") is not None:
        lines.append(f"{v['new_followers'] / max(1, v['views']) * 1000:.1f} new followers per 1K views")
    return {"item_id": item_id, "caption": v.get("caption"), "views": v.get("views"), "views_index": v["views_index"],
            "completion": v.get("completion"), "retention_3s": at3, "top_sources": src, "lines": lines,
            "share_url": v.get("share_url"), "label": "measured metrics, estimated comparisons"}
