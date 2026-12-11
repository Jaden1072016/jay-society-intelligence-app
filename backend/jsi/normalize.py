"""Pure normalizers: provider payload (untrusted) -> typed dicts ready for storage.

Rules: a missing metric is None (never 0); distributions are sorted lists of {key, pct};
numbers arriving as strings are parsed; anything malformed is skipped, not guessed.
Shapes verified against live TikTok MCP responses (2026-12-11).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any

UTC = dt.timezone.utc


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return None
    return None


def _int(v: Any) -> int | None:
    f = _num(v)
    return int(round(f)) if f is not None else None


def _str(v: Any, limit: int = 5000) -> str | None:
    if v is None:
        return None
    s = str(v)
    return s[:limit]


def _epoch(v: Any) -> dt.datetime | None:
    f = _num(v)
    if f is None or f <= 0:
        return None
    if f > 1e12:  # milliseconds
        f /= 1000.0
    try:
        return dt.datetime.fromtimestamp(f, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _date(v: Any) -> dt.date | None:
    if not isinstance(v, str):
        return None
    try:
        return dt.date.fromisoformat(v[:10])
    except ValueError:
        return None


def distribution(items: Any, key: str, value: str = "percentage") -> list[dict] | None:
    """[{age:'18-24', percentage:0.36}, ...] -> [{'key':'18-24','pct':0.36}] sorted desc. None if absent."""
    if not isinstance(items, list):
        return None
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        k, p = it.get(key), _num(it.get(value))
        if k is None or p is None:
            continue
        out.append({"key": str(k)[:80], "pct": round(p, 6)})
    out.sort(key=lambda d: -d["pct"])
    return out


def hourly(items: Any) -> list[dict] | None:
    """audience_activity -> [{'hour':0..23,'count':n}] sorted by hour. Timezone unverified (stored raw)."""
    if not isinstance(items, list):
        return None
    out = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        h, c = _int(it.get("hour")), _int(it.get("count"))
        if h is None or c is None or not 0 <= h <= 23:
            continue
        out[h] = c
    return [{"hour": h, "count": out[h]} for h in sorted(out)] or None


def retention_curve(items: Any) -> list[dict] | None:
    if not isinstance(items, list):
        return None
    pts = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        s, p = _num(it.get("second")), _num(it.get("percentage"))
        if s is None or p is None:
            continue
        pts[s] = p
    return [{"s": s, "pct": pts[s]} for s in sorted(pts)] or None


# ------------------------------------------------------------------ account_user_get
ACCOUNT_DAILY_FIELDS = (
    "video_views", "unique_video_views", "profile_views", "likes", "comments", "shares",
    "followers_count", "daily_new_followers", "daily_lost_followers", "daily_total_followers",
    "engaged_audience", "bio_link_clicks",
)


def account(data: dict) -> tuple[dict, list[dict]]:
    """Returns (snapshot, daily_rows)."""
    if not isinstance(data, dict):
        raise ValueError("account payload is not an object")
    snap = {
        "username": _str(data.get("username"), 80),
        "display_name": _str(data.get("display_name"), 120),
        "followers_count": _int(data.get("followers_count")),
        "following_count": _int(data.get("following_count")),
        "total_likes": _int(data.get("total_likes")),
        "videos_count": _int(data.get("videos_count")),
        "is_business_account": data.get("is_business_account") if isinstance(data.get("is_business_account"), bool) else None,
        "has_advanced_access": data.get("has_advanced_access") if isinstance(data.get("has_advanced_access"), bool) else None,
        "audience_ages": distribution(data.get("audience_ages"), "age"),
        "audience_genders": distribution(data.get("audience_genders"), "gender"),
        "audience_countries": distribution(data.get("audience_countries"), "country"),
        "audience_cities": distribution(data.get("audience_cities"), "city_name")
        or distribution(data.get("audience_cities"), "city"),
    }
    days = []
    for m in data.get("metrics") or []:
        if not isinstance(m, dict):
            continue
        d = _date(m.get("date"))
        if d is None:
            continue
        row: dict[str, Any] = {"date": d}
        for f in ACCOUNT_DAILY_FIELDS:
            row[f] = _int(m.get(f)) if f in m else None
        row["audience_activity"] = hourly(m.get("audience_activity"))
        days.append(row)
    days.sort(key=lambda r: r["date"])
    return snap, days


def merge_daily(existing: dict | None, new: dict) -> tuple[dict, dict]:
    """Latest observation wins, except a 0/None that would overwrite a previously observed
    positive value (TikTok can zero-fill a day before it settles). Returns (merged, overrides)."""
    if not existing:
        return dict(new), {}
    merged, overrides = dict(existing), {}
    for k, v in new.items():
        if k == "date":
            continue
        old = existing.get(k)
        if k == "audience_activity":
            if v:
                merged[k] = v
            continue
        if v is None:
            continue
        if v == 0 and isinstance(old, int) and old > 0:
            overrides[k] = {"kept": old, "ignored": 0}
            continue
        merged[k] = v
    return merged, overrides


# ------------------------------------------------------------------ account_user_post_list_get
POST_FIELDS = [
    "item_id", "create_time", "caption", "video_duration", "media_type", "share_url", "embed_url",
    "thumbnail_url", "likes", "comments", "shares", "favorites", "reach", "video_views",
    "total_time_watched", "average_time_watched", "full_video_watched_rate", "new_followers",
    "profile_views", "video_view_retention", "impression_sources", "audience_types",
    "audience_countries", "audience_genders", "engagement_likes",
]

SNAPSHOT_METRICS = (
    "video_views", "reach", "likes", "comments", "shares", "favorites", "new_followers", "profile_views",
    "total_time_watched", "average_time_watched", "full_video_watched_rate", "impression_sources",
    "audience_types", "audience_countries", "audience_genders", "retention", "engagement_likes",
)


def post(v: dict, observed_at: dt.datetime) -> tuple[dict, dict] | None:
    """One post -> (video_row, snapshot_row) or None if no usable id."""
    if not isinstance(v, dict):
        return None
    item_id = _str(v.get("item_id"), 40)
    if not item_id or not item_id.isdigit():
        return None
    created = _epoch(v.get("create_time"))
    video = {
        "item_id": item_id,
        "create_time": created,
        "caption": _str(v.get("caption"), 4000),
        "video_duration": _num(v.get("video_duration")),
        "media_type": _str(v.get("media_type"), 24),
        "share_url": _str(v.get("share_url"), 1000),
        "embed_url": _str(v.get("embed_url"), 1000),
        "thumbnail_url": None,  # signed CDN URL; expires and is not stored
    }
    snap = {
        "video_views": _int(v.get("video_views")),
        "reach": _int(v.get("reach")),
        "likes": _int(v.get("likes")),
        "comments": _int(v.get("comments")),
        "shares": _int(v.get("shares")),
        "favorites": _int(v.get("favorites")),
        "new_followers": _int(v.get("new_followers")),
        "profile_views": _int(v.get("profile_views")),
        "total_time_watched": _num(v.get("total_time_watched")),
        "average_time_watched": _num(v.get("average_time_watched")),
        "full_video_watched_rate": _num(v.get("full_video_watched_rate")),
        "impression_sources": distribution(v.get("impression_sources"), "impression_source"),
        "audience_types": distribution(v.get("audience_types"), "type"),
        "audience_countries": distribution(v.get("audience_countries"), "country") or None,
        "audience_genders": distribution(v.get("audience_genders"), "gender") or None,
        "retention": retention_curve(v.get("video_view_retention")),
        "engagement_likes": retention_curve(v.get("engagement_likes")),
    }
    snap["age_hours"] = round((observed_at - created).total_seconds() / 3600, 2) if created else None
    snap["zero_filled"] = bool(snap["video_views"] == 0 and (snap["likes"] or 0) == 0 and (snap["reach"] or 0) == 0
                               and created is not None and (observed_at - created).total_seconds() > 3 * 86400)
    snap["metrics_hash"] = metrics_hash(snap)
    return video, snap


def metrics_hash(snap: dict) -> str:
    body = {k: snap.get(k) for k in SNAPSHOT_METRICS}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def post_page(data: dict) -> tuple[list[dict], int | None, bool]:
    if not isinstance(data, dict):
        raise ValueError("post list payload is not an object")
    vids = data.get("videos")
    vids = vids if isinstance(vids, list) else []
    return vids, _int(data.get("cursor")), bool(data.get("has_more"))


# ------------------------------------------------------------------ discovery
def keywords(data: dict) -> list[str]:
    kws = data.get("search_keywords") if isinstance(data, dict) else None
    out, seen = [], set()
    for k in kws or []:
        if isinstance(k, str):
            s = " ".join(k.split())[:255]
            if s and s.lower() not in seen:
                seen.add(s.lower())
                out.append(s)
    return out


def hashtags(data: dict) -> list[dict]:
    out = []
    for i, h in enumerate((data or {}).get("suggestions") or []):
        if not isinstance(h, dict) or not isinstance(h.get("name"), str):
            continue
        name = h["name"].lstrip("#").strip()[:160]
        if not name:
            continue
        out.append({"name": name, "rank": i + 1, "post_count": _int(h.get("post_count")),
                    "view_count": _int(h.get("view_count"))})
    return out


def cml(data: dict) -> list[dict]:
    out = []
    for t in (data or {}).get("list") or []:
        if not isinstance(t, dict) or not t.get("commercial_music_id"):
            continue
        hist = []
        for h in t.get("trending_history") or []:
            if isinstance(h, dict) and _date(h.get("date")) and _int(h.get("rank_position_daily")) is not None:
                hist.append({"date": h["date"][:10], "rank": _int(h.get("rank_position_daily"))})
        hist.sort(key=lambda r: r["date"])
        genres = [str(g)[:40] for g in (t.get("genres") or []) if isinstance(g, str)]
        out.append({
            "commercial_music_id": str(t["commercial_music_id"])[:40],
            "name": _str(t.get("commercial_music_name"), 300),
            "artist": _str(t.get("artist"), 300),
            "genres": genres or None,
            "rank": _int(t.get("rank_position")),
            "duration": _int(t.get("duration")),
            "rank_history": hist or None,
        })
    return out


def cml_momentum(rank_history: list[dict] | None) -> float | None:
    """Positive = climbing. Compares mean rank of the last 3 days vs the 3 before."""
    if not rank_history or len(rank_history) < 4:
        return None
    ranks = [r["rank"] for r in rank_history]
    recent, prior = ranks[-3:], ranks[-6:-3] or ranks[:1]
    return round(sum(prior) / len(prior) - sum(recent) / len(recent), 2)


def comments(data: dict) -> list[dict]:
    out = []
    items = (data or {}).get("comments") or (data or {}).get("list") or []
    for c in items:
        if not isinstance(c, dict):
            continue
        text = c.get("text")
        cid = c.get("comment_id") or c.get("id")
        if not isinstance(text, str) or not cid:
            continue
        t = text.strip()[:2000]
        out.append({
            "comment_key": hashlib.sha256(str(cid).encode()).hexdigest(),
            "created_at": _epoch(c.get("create_time")),
            "text": t,
            "likes": _int(c.get("likes")),
            "replies": _int(c.get("replies")),
            "is_question": "?" in t or t.lower().startswith(("how ", "what ", "why ", "when ", "where ", "who ", "can you", "do you")),
            "is_owner": bool(c.get("owner")),
        })
    return out


def cml_examples(data: dict) -> list[dict]:
    out, seen = [], set()
    items = (data or {}).get("videos") or (data or {}).get("list") or (data or {}).get("posts") or []
    for v in items:
        if not isinstance(v, dict):
            continue
        vid = v.get("video_id") or v.get("item_id") or v.get("id")
        if not vid or str(vid) in seen:
            continue
        seen.add(str(vid))
        url = v.get("share_url") or v.get("video_link") or v.get("embed_url") or v.get("url")
        out.append({"video_id": str(vid)[:40], "share_url": _str(url, 1000)})
    return out
