"""Behind-the-scenes intelligence: categorization, posting times, keyword (SEO) scores, hashtag sets.

Every output carries a label: measured (directly from a provider), estimated (derived by our math
from measured data), hypothesis (an assumption we are testing), or missing (no data; weight is
redistributed and confidence drops). Content-specific: dance/music is never penalized for lacking
on-screen text or speech.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import statistics
from collections import defaultdict
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import (
    AccountDaily, CompetitorVideoSnapshot, Creator, HashtagSnapshot, OwnVideo, OwnVideoSnapshot, SearchSnapshot,
    SoundSnapshot,
)

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc

LEXICON: dict[str, list[str]] = {
    "videochat": ["omegle", "monkey app", "ome tv", "ometv", "umingle", "video chat", "omegle rizz"],
    "interviews": ["interview", "asking strangers", "street interview", "podcast"],
    "relatable": ["relatable", "pov", "skit"],
    "rizz": ["rizz", "dating", "pickup", "girlfriend", "crush", "date", "flirt"],
    "reactions": ["reaction", "reacting", "react", "reactionvideos", "watching"],
    "talking": ["opinion", "hot take", "storytime", "story time", "rant", "debate"],
    "dance": ["dance", "dancing", "choreo", "dancetrend", "music", "song", "remix"],
    "gta": ["gta", "gta rp", "gtarp", "gta 6", "gtavi", "gta vi", "vice city", "leonida", "los santos", "fivem"],
    "streaming": ["stream", "streamer", "kick", "twitch", "livestream", "streamerclips", "kai cenat", "ishowspeed",
                  "clips", "funnymoments"],
    "lifestyle": ["gym", "workout", "lifestyle", "day in my life", "vlog", "fit", "gains"],
}
GAMING_WORDS = ["game", "gaming", "fortnite", "call of duty", "cod", "2k", "minecraft", "roblox", "valorant", "days gone",
                "warzone", "madden", "fifa", "nba 2k", "gta"]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9# ]", " ", s.lower())).strip()


def categorize(text: str | None) -> list[str]:
    """Return matching category keys ordered by match strength (empty if none)."""
    if not text:
        return []
    t = " " + _norm(text).replace("#", " ") + " "
    hits = []
    for cat, words in LEXICON.items():
        n = sum(1 for w in words if f" {w} " in t or (len(w) > 4 and w in t))
        if n:
            hits.append((n, cat))
    if not any(c == "gta" for _, c in hits) and any(f" {w} " in t for w in GAMING_WORDS):
        hits.append((1, "streaming"))
    return [c for _, c in sorted(hits, key=lambda x: -x[0])]


def relevance(text: str, profile_interests: list[str] | None = None) -> float:
    """0..1 audience relevance: category match + target-interest vocabulary."""
    cats = categorize(text)
    base = 0.0
    if cats:
        base = 0.7 + 0.1 * min(2, len(cats) - 1)
    t = _norm(text)
    if any(w in t for w in GAMING_WORDS):
        base = max(base, 0.6)
    # clearly off-audience topics (home decor, finance, etc.) stay low
    return round(min(1.0, base), 3)


# ------------------------------------------------------------------------------- own history
def own_video_table(db: Session) -> list[dict]:
    """Latest snapshot per own video + categories (estimated from caption)."""
    latest = (select(OwnVideoSnapshot.item_id, func.max(OwnVideoSnapshot.observed_at).label("m"))
              .group_by(OwnVideoSnapshot.item_id).subquery())
    rows = db.execute(
        select(OwnVideo, OwnVideoSnapshot)
        .join(latest, latest.c.item_id == OwnVideo.item_id)
        .join(OwnVideoSnapshot, (OwnVideoSnapshot.item_id == latest.c.item_id) & (OwnVideoSnapshot.observed_at == latest.c.m))
    ).all()
    out = []
    for v, s in rows:
        cats = [v.category] if v.category else categorize(v.caption)
        out.append({
            "item_id": v.item_id, "caption": v.caption, "create_time": v.create_time, "duration": v.video_duration,
            "categories": cats, "views": s.video_views, "reach": s.reach, "likes": s.likes, "comments": s.comments,
            "shares": s.shares, "favorites": s.favorites, "new_followers": s.new_followers,
            "avg_watch": s.average_time_watched, "completion": s.full_video_watched_rate,
            "retention": s.retention, "sources": s.impression_sources, "types": s.audience_types,
            "zero_filled": s.zero_filled, "share_url": v.share_url,
        })
    return out


def category_performance(videos: list[dict]) -> dict[str, dict]:
    """Per category: n, median views, index vs account median (estimated). Needs >= 2 videos to count."""
    views = [v["views"] for v in videos if v["views"] is not None and not v["zero_filled"]]
    acct_med = statistics.median(views) if views else None
    by: dict[str, list[dict]] = defaultdict(list)
    for v in videos:
        for c in v["categories"][:1]:
            by[c].append(v)
    out = {}
    for c, vs in by.items():
        cv = [v["views"] for v in vs if v["views"] is not None]
        comp = [v["completion"] for v in vs if v["completion"] is not None]
        if not cv:
            continue
        med = statistics.median(cv)
        out[c] = {
            "n": len(cv), "median_views": med,
            "index": round(med / acct_med, 2) if acct_med else None,
            "median_completion": round(statistics.median(comp), 4) if comp else None,
            "best": max(vs, key=lambda v: v["views"] or 0)["item_id"],
        }
    return {"account_median_views": acct_med, "categories": out}


def own_history_score(cat: str, perf: dict) -> tuple[float | None, str]:
    c = perf["categories"].get(cat)
    if not c or c["n"] < 2 or c["index"] is None:
        return None, "missing"
    # index 1.0 (= account median) -> 0.5; 2x -> ~0.83; 0.5x -> ~0.17
    return round(1 / (1 + math.exp(-1.5 * math.log2(max(c["index"], 0.05)))), 3), "estimated"


# ------------------------------------------------------------------------------- posting times
def posting_times(db: Session, experiment_slots: list[str]) -> dict:
    """Combine follower activity (measured) with own-post performance by ET posting hour (estimated).
    The activity hours' clock is decided by `activity_timezone_fit` (TikTok does not label it;
    third-party guides mostly say UTC) and can be overridden with the `activity_hours_tz` setting."""
    from .models import AccountSnapshot, Setting
    since = dt.date.today() - dt.timedelta(days=21)
    acts = db.scalars(select(AccountDaily.audience_activity).where(AccountDaily.date >= since)).all()
    hourly = defaultdict(list)
    for a in acts:
        for h in a or []:
            hourly[int(h["hour"])].append(h["count"])
    mean_hourly = {h: statistics.mean(c) for h, c in hourly.items()}
    snap = db.scalars(select(AccountSnapshot).order_by(AccountSnapshot.observed_at.desc()).limit(1)).first()
    fit = activity_timezone_fit(mean_hourly, snap.audience_countries if snap else None)
    override = db.get(Setting, "activity_hours_tz")
    tz_name = (override.value if override and override.value in ("UTC", "America/New_York") else None) or fit["basis"]
    src_tz = UTC if tz_name == "UTC" else ET
    activity_et = {}
    ref = dt.datetime.now(src_tz).replace(minute=0, second=0, microsecond=0)
    for h, m in mean_hourly.items():
        activity_et[ref.replace(hour=h).astimezone(ET).hour] = round(m, 1)
    vids = own_video_table(db)
    perf_by_hour = defaultdict(list)
    for v in vids:
        if v["create_time"] and v["views"] is not None:
            perf_by_hour[v["create_time"].astimezone(ET).hour].append(v["views"])
    med_all = statistics.median([x for l in perf_by_hour.values() for x in l]) if perf_by_hour else None
    perf_index = {h: round(statistics.median(l) / med_all, 2) for h, l in perf_by_hour.items() if med_all and len(l) >= 2}
    # candidate posting hour = 1h before an activity peak (time to get distributed)
    peaks = sorted(activity_et.items(), key=lambda kv: -kv[1])[:4]
    windows = []
    for h, cnt in peaks:
        post_h = (h - 1) % 24
        windows.append({"post_at_et": f"{post_h:02d}:00", "peak_hour_et": f"{h:02d}:00", "activity": cnt,
                        "own_index": perf_index.get(post_h), "label": "estimated"})
    best = windows[0]["post_at_et"] if windows else None
    return {
        "best_window_et": best,
        "windows": windows,
        "experiment_slots_et": experiment_slots,
        "activity_by_hour_et": [{"hour": h, "avg": activity_et[h]} for h in sorted(activity_et)],
        "own_index_by_hour_et": perf_index,
        "activity_timezone": {**fit, "used": tz_name, "overridden": bool(override and override.value)},
        "notes": [
            f"TikTok reports follower activity by hour without a timezone. We read it as {tz_name}"
            + (" (your override)." if override and override.value else f" ({fit.get('note') or 'default; most guides say UTC'}).")
            + " Times shown here are converted to New York time.",
            "Your followers are spread across many countries, so the peak reflects all of them, not only US viewers.",
            "Own-performance by hour needs 2+ posts per hour to count; few posts means low confidence.",
        ],
        "confidence": "medium" if len(acts) >= 7 and perf_index else ("low" if acts else "none"),
    }


def slot_evidence(timing: dict | None, slot: str | None) -> dict | None:
    """Why this posting time: the data behind it, its label and its limits (shown on every idea)."""
    if not slot:
        return None
    timing = timing or {}
    tz = (timing.get("activity_timezone") or {}).get("used") or "UTC"
    lines, label = [], "test"
    win = next((w for w in timing.get("windows") or [] if w.get("post_at_et") == slot), None)
    if slot == timing.get("best_window_et") and win:
        label = "estimated"
        peaks = ", ".join(f"{w['peak_hour_et']} ({w['activity']:g})" for w in (timing.get("windows") or [])[:3])
        lines.append(f"Your followers are most active around {win['peak_hour_et']} New York time: on average "
                     f"{win['activity']:g} of your followers were active in that hour (TikTok follower-activity data, "
                     f"last 21 days). Top hours: {peaks}.")
        lines.append("The app suggests posting one hour before the peak so the video has time to be shown to people "
                     "before most of them are online. That one-hour lead is a rule of thumb, not something measured "
                     "on your account.")
        lines.append(f"TikTok does not say which time zone these hours use; the app reads them as {tz}"
                     + (" (your setting)." if (timing.get("activity_timezone") or {}).get("overridden") else
                        ". If that is wrong, every suggested time is shifted (you can change it in Settings)."))
        if win.get("own_index") is not None:
            lines.append(f"Your own videos posted at {slot} got {win['own_index']:g}x your usual views (2+ posts).")
        else:
            lines.append(f"You have not posted at {slot} at least twice yet, so your own results do not confirm it.")
    else:
        lines.append(f"{slot} is one of your test slots ({', '.join(timing.get('experiment_slots_et') or [])}). Ideas "
                     "rotate through them so the app can compare hours on your own account; there is no evidence yet "
                     "that it beats the others.")
        if timing.get("best_window_et"):
            lines.append(f"The follower-activity estimate is {timing['best_window_et']} (see the first idea).")
    return {"slot_et": slot, "label": label, "confidence": timing.get("confidence") or "none", "why": lines}


def suggested_slot(timing: dict, rank: int) -> str | None:
    slots = timing.get("experiment_slots_et") or []
    best = timing.get("best_window_et")
    pool = [s for s in ([best] if best else []) + slots if s]
    seen, uniq = set(), []
    for s in pool:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq[rank % len(uniq)] if uniq else None


# ------------------------------------------------------------------------------- keywords (SEO)
def keyword_history(db: Session, days: int = 14) -> dict[str, list[dict]]:
    since = dt.datetime.now(UTC) - dt.timedelta(days=days)
    hist: dict[str, list[dict]] = defaultdict(list)
    for s in db.scalars(select(SearchSnapshot).where(SearchSnapshot.observed_at >= since).order_by(SearchSnapshot.observed_at)):
        for i, k in enumerate(s.keywords or []):
            hist[k.lower()].append({"at": s.observed_at, "kind": s.kind, "seed": s.seed, "rank": i + 1, "keyword": k})
    return hist


def hashtag_latest(db: Session) -> dict[str, dict]:
    """name -> latest {post_count, view_count, prev_view_count, observed_at}."""
    rows = db.scalars(select(HashtagSnapshot).order_by(HashtagSnapshot.observed_at)).all()
    out: dict[str, dict] = {}
    for r in rows:
        prev = out.get(r.name.lower())
        out[r.name.lower()] = {
            "name": r.name, "seed": r.seed, "post_count": r.post_count, "view_count": r.view_count,
            "observed_at": r.observed_at,
            "prev_view_count": prev["view_count"] if prev and prev["observed_at"] < r.observed_at - dt.timedelta(hours=12) else (prev or {}).get("prev_view_count"),
            "prev_at": prev["observed_at"] if prev and prev["observed_at"] < r.observed_at - dt.timedelta(hours=12) else (prev or {}).get("prev_at"),
        }
    return out


def competition_score(post_count: int | None) -> tuple[float | None, str]:
    """Higher = less competition. 1K posts -> ~0.83, 100K -> 0.5, 10M -> ~0.17."""
    if not post_count:
        return None, "missing"
    return round(max(0.0, min(1.0, 1 - (math.log10(post_count) - 2) / 6)), 3), "estimated"


def keyword_scores(db: Session, breakout_captions: list[str] | None = None) -> list[dict]:
    """Spec SEO score: 30% relevance, 20% proxy demand, 20% momentum, 15% competition,
    10% breakout evidence, 5% freshness. Missing components are dropped and weights renormalized."""
    hist = keyword_history(db)
    tags = hashtag_latest(db)
    now = dt.datetime.now(UTC)
    caps = [_norm(c) for c in (breakout_captions or [])]
    out = []
    for key, obs in hist.items():
        kw = obs[-1]["keyword"]
        rel = relevance(kw)
        if rel < 0.3:
            continue
        best_rank = min(o["rank"] for o in obs)
        in_general = any(o["kind"] in ("general", "personalized") for o in obs)
        demand = min(1.0, (21 - best_rank) / 20 * 0.8 + (0.2 if in_general else 0))
        days_seen = len({o["at"].date() for o in obs})
        ranks_by_day = defaultdict(list)
        for o in obs:
            ranks_by_day[o["at"].date()].append(o["rank"])
        d_sorted = sorted(ranks_by_day)
        momentum, m_label = None, "missing"
        if len(d_sorted) >= 2:
            first, last = min(ranks_by_day[d_sorted[0]]), min(ranks_by_day[d_sorted[-1]])
            momentum = round(max(0.0, min(1.0, 0.5 + (first - last) / 20)), 3)
            m_label = "estimated"
        tag = tags.get(kw.replace(" ", "").lower())
        comp, c_label = competition_score(tag["post_count"] if tag else None)
        nk = _norm(kw)
        breakout = None
        if caps:
            breakout = 1.0 if any(nk in c for c in caps) else 0.0
        first_seen = obs[0]["at"]
        fresh = 1.0 if now - first_seen < dt.timedelta(days=3) else 0.4
        comps = {
            "relevance": (rel, 0.30, "estimated"),
            "proxy_demand": (round(demand, 3), 0.20, "measured"),
            "momentum": (momentum, 0.20, m_label),
            "competition": (comp, 0.15, c_label),
            "breakout": (breakout, 0.10, "measured" if breakout is not None else "missing"),
            "freshness": (fresh, 0.05, "measured"),
        }
        score, conf = weighted(comps)
        out.append({"keyword": kw, "score": score, "confidence": conf, "category": (categorize(kw) or ["general"])[0],
                    "best_rank": best_rank, "days_seen": days_seen, "hashtag": tag["name"] if tag else None,
                    "components": {k: {"value": v, "weight": w, "label": l} for k, (v, w, l) in comps.items()}})
    out.sort(key=lambda r: -r["score"])
    return out


def weighted(comps: dict[str, tuple]) -> tuple[float, str]:
    have = {k: (v, w) for k, (v, w, _l) in comps.items() if v is not None}
    total_w = sum(w for _v, w in have.values())
    if total_w == 0:
        return 0.0, "low"
    score = sum(v * w for v, w in have.values()) / total_w
    coverage = total_w / sum(w for _v, w, _l in comps.values())
    conf = "high" if coverage >= 0.85 else "medium" if coverage >= 0.6 else "low"
    return round(score * 100, 1), conf


def hashtag_set(db: Session, category: str, seeds: list[str], extra: list[str] | None = None, n: int = 5) -> list[dict]:
    """A mixed set: 1 broad, 2 mid, 2 niche (by lifetime post count), plus the brand tag."""
    tags = [t for t in hashtag_latest(db).values() if t["seed"] in seeds or t["name"].lower() in (extra or [])]
    tags = [t for t in tags if t["post_count"]]
    broad = sorted([t for t in tags if t["post_count"] >= 1_000_000], key=lambda t: -t["view_count"] or 0)[:1]
    mid = sorted([t for t in tags if 50_000 <= t["post_count"] < 1_000_000], key=lambda t: -(t["view_count"] or 0))[:2]
    niche = sorted([t for t in tags if t["post_count"] < 50_000], key=lambda t: -(t["view_count"] or 0))[:2]
    chosen = broad + mid + niche
    out = [{"tag": "#" + t["name"], "posts": t["post_count"], "views": t["view_count"],
            "size": "broad" if t in broad else "mid" if t in mid else "niche"} for t in chosen][:n]
    out.append({"tag": "#jaysociety", "posts": None, "views": None, "size": "brand"})
    return out


# ------------------------------------------------------------------------------- creators
def creator_breakouts(db: Session, days: int = 21, min_ratio: float = 2.0) -> list[dict]:
    """Watchlist videos that beat their creator's median views by min_ratio (estimated)."""
    since = dt.datetime.now(UTC) - dt.timedelta(days=60)
    rows = db.scalars(select(CompetitorVideoSnapshot).where(CompetitorVideoSnapshot.observed_at >= since)).all()
    latest: dict[str, CompetitorVideoSnapshot] = {}
    for r in rows:
        if r.video_id not in latest or r.observed_at > latest[r.video_id].observed_at:
            latest[r.video_id] = r
    by_creator: dict[str, list] = defaultdict(list)
    for r in latest.values():
        if r.views is not None:
            by_creator[r.creator_handle].append(r)
    cut = dt.datetime.now(UTC) - dt.timedelta(days=days)
    out = []
    for h, vs in by_creator.items():
        if len(vs) < 4:
            continue
        med = statistics.median(v.views for v in vs)
        for v in vs:
            if med and v.views / med >= min_ratio and (v.posted_at is None or v.posted_at >= cut):
                out.append({"handle": h, "video_id": v.video_id, "views": v.views, "ratio": round(v.views / med, 2),
                            "caption": v.caption, "url": v.url, "posted_at": v.posted_at,
                            "categories": categorize(v.caption), "observed_at": v.observed_at})
    out.sort(key=lambda r: -r["ratio"])
    return out


def sound_climbers(db: Session, limit: int = 10) -> list[dict]:
    last = db.scalar(select(func.max(SoundSnapshot.observed_at)).where(SoundSnapshot.date_range == "7DAY"))
    if not last:
        return []
    rows = db.scalars(select(SoundSnapshot).where(SoundSnapshot.observed_at == last, SoundSnapshot.date_range == "7DAY")).all()
    from .normalize import cml_momentum
    out = []
    for r in rows:
        m = cml_momentum(r.rank_history)
        out.append({"id": r.commercial_music_id, "name": r.name, "artist": r.artist, "rank": r.rank,
                    "genres": r.genres, "momentum": m, "observed_at": r.observed_at})
    out.sort(key=lambda r: (-(r["momentum"] or -99), r["rank"] or 999))
    return out[:limit]


def watchlist(db: Session) -> list[Creator]:
    return list(db.scalars(select(Creator).order_by(Creator.active.desc(), Creator.handle)))


# ------------------------------------------------------------------------------- activity timezone
# Typical share of daily short-video activity by LOCAL hour (0-23). A generic evening-peaked curve
# (hypothesis); only its shape matters for the fit below.
DIURNAL = [0.55, 0.40, 0.28, 0.20, 0.15, 0.14, 0.18, 0.28, 0.38, 0.45, 0.50, 0.55, 0.60, 0.62, 0.64, 0.66,
           0.70, 0.76, 0.84, 0.92, 1.00, 1.00, 0.92, 0.75]
# Winter UTC offsets for countries common in this audience (US weighted towards Eastern/Central).
COUNTRY_OFFSET = {"US": -5.6, "CA": -5.5, "MX": -6, "BR": -3, "GB": 0, "IE": 0, "FR": 1, "DE": 1, "NL": 1, "ES": 1,
                  "IT": 1, "DZ": 1, "MA": 1, "TN": 1, "NG": 1, "EG": 2, "ZA": 2, "TR": 3, "IQ": 3, "SA": 3, "KE": 3,
                  "AE": 4, "PK": 5, "IN": 5.5, "BD": 6, "MM": 6.5, "TH": 7, "VN": 7, "ID": 7, "PH": 8, "MN": 8, "MY": 8,
                  "CN": 8, "JP": 9, "KR": 9, "AU": 10}


def _local_curve(offset: float) -> list[float]:
    """Expected activity per UTC hour for a population at `offset` hours from UTC."""
    out = []
    for h in range(24):
        x = (h + offset) % 24
        lo, frac = int(x) % 24, x - int(x)
        out.append(DIURNAL[lo] * (1 - frac) + DIURNAL[(lo + 1) % 24] * frac)
    return out


def _pearson(a: list[float], b: list[float]) -> float | None:
    if len(a) != len(b) or len(a) < 3:
        return None
    ma, mb = statistics.mean(a), statistics.mean(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    da = math.sqrt(sum((x - ma) ** 2 for x in a))
    dbb = math.sqrt(sum((y - mb) ** 2 for y in b))
    return round(num / (da * dbb), 3) if da and dbb else None


def activity_timezone_fit(hourly: dict[int, float], countries: list[dict] | None) -> dict:
    """Which clock are TikTok's `audience_activity` hours on? Build the activity curve we would
    expect in UTC from the follower country mix, then test shifts. `reported = UTC + shift`.
    shift 0 => UTC; shift -5 => US Eastern (account-local)."""
    if len(hourly) < 20:
        return {"basis": "UTC", "method": "default", "label": "hypothesis", "fits": {}}
    expected = [0.0] * 24
    known = 0.0
    for c in countries or []:
        code, share = str(c.get("key") or c.get("country") or "").upper(), float(c.get("pct") or c.get("percentage") or 0)
        if share > 1:
            share /= 100
        off = COUNTRY_OFFSET.get(code)
        if off is None or share <= 0:
            continue
        known += share
        for h, v in enumerate(_local_curve(off)):
            expected[h] += share * v
    if known < 0.25:  # too little of the audience is located to say anything
        return {"basis": "UTC", "method": "default", "label": "hypothesis", "located_share": round(known, 3), "fits": {}}
    obs = [hourly.get(h, 0.0) for h in range(24)]
    fits = {}
    for shift in range(-12, 12):
        # reported hour r corresponds to UTC hour r - shift
        fits[shift] = _pearson(obs, [expected[(r - shift) % 24] for r in range(24)])
    utc, et = fits.get(0) or -1, fits.get(-5) or -1
    best = max(fits, key=lambda k: fits[k] if fits[k] is not None else -2)
    basis = "UTC" if utc >= et else "America/New_York"
    margin = abs(utc - et)
    return {"basis": basis, "method": "country-mix fit", "label": "estimated",
            "confidence": "medium" if margin >= 0.15 else "low", "fit_utc": utc, "fit_et": et,
            "best_shift_hours": best, "best_fit": fits[best], "located_share": round(known, 3),
            "note": ("Hours fit the follower country mix better as UTC" if basis == "UTC"
                     else "Hours fit better as US Eastern (account-local)") + f" (r={max(utc, et):.2f} vs {min(utc, et):.2f})."}
