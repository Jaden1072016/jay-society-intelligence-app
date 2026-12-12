"""vidIQ TikTok creator payloads -> CompetitorVideoSnapshot rows.

The exact field names on the API-key surface are verified on first production run; this normalizer
accepts the common aliases and leaves anything unrecognized as None. Raw payloads are kept 90 days so
rows can be re-derived if the mapping changes.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from .normalize import _epoch, _int, _num, _str

ALIASES = {
    "video_id": ("id", "video_id", "videoId", "aweme_id", "item_id"),
    "views": ("views", "view_count", "viewCount", "play_count", "playCount", "plays"),
    "likes": ("likes", "like_count", "likeCount", "digg_count", "diggCount"),
    "comments": ("comments", "comment_count", "commentCount"),
    "shares": ("shares", "share_count", "shareCount"),
    "saves": ("saves", "save_count", "saveCount", "collect_count", "collectCount", "favorites"),
    "duration_s": ("duration", "length", "duration_s", "durationSeconds", "video_duration", "lengthSeconds"),
    "caption": ("caption", "description", "desc", "title", "text"),
    "url": ("url", "share_url", "webVideoUrl", "link", "video_url"),
    "posted_at": ("posted_at", "postedAt", "postDate", "post_date", "create_time", "createTime", "created_at", "createdAt", "publishedAt", "published_at", "date"),
}


def _pick(d: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    stats = d.get("stats") or d.get("statistics")
    if isinstance(stats, dict):
        for k in keys:
            if k in stats and stats[k] not in (None, ""):
                return stats[k]
    return None


def _when(v: Any) -> dt.datetime | None:
    if isinstance(v, str) and not v.strip().isdigit():
        try:
            t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
            return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            return None
    return _epoch(v)


def _find_list(obj: Any, depth: int = 0) -> list | None:
    """Find the first list of dicts that look like videos."""
    if depth > 4:
        return None
    if isinstance(obj, str):
        if not obj.lstrip().startswith(("{", "[")):
            return None
        try:
            obj = json.loads(obj)
        except ValueError:
            return None
    if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
        if any(_pick(x, ALIASES["video_id"]) for x in obj):
            return obj
    if isinstance(obj, dict):
        for k in ("videos", "items", "data", "results", "result", "content", "structuredContent"):
            if k in obj:
                r = _find_list(obj[k], depth + 1)
                if r:
                    return r
        for v in obj.values():
            if isinstance(v, (list, dict, str)):
                r = _find_list(v, depth + 1)
                if r:
                    return r
    if isinstance(obj, list):
        for v in obj:
            r = _find_list(v, depth + 1)
            if r:
                return r
    return None


def creator_videos(payload: Any) -> list[dict]:
    out = []
    for v in _find_list(payload) or []:
        vid = _pick(v, ALIASES["video_id"])
        if vid is None:
            continue
        out.append({
            "video_id": str(vid)[:40],
            "views": _int(_pick(v, ALIASES["views"])),
            "likes": _int(_pick(v, ALIASES["likes"])),
            "comments": _int(_pick(v, ALIASES["comments"])),
            "shares": _int(_pick(v, ALIASES["shares"])),
            "saves": _int(_pick(v, ALIASES["saves"])),
            "duration_s": _num(_pick(v, ALIASES["duration_s"])),
            "caption": _str(_pick(v, ALIASES["caption"]), 2000),
            "url": _str(_pick(v, ALIASES["url"]), 1000),
            "posted_at": _when(_pick(v, ALIASES["posted_at"])),
        })
    return out


def follower_count(payload: Any) -> int | None:
    def walk(o: Any, depth: int = 0) -> int | None:
        if depth > 4:
            return None
        if isinstance(o, dict):
            for k in ("followers", "follower_count", "followerCount", "followers_count", "fans"):
                if k in o and _int(o[k]) is not None:
                    return _int(o[k])
            for v in o.values():
                r = walk(v, depth + 1)
                if r is not None:
                    return r
        return None
    return walk(payload)


# --------------------------------------------------------------------------- markdown surfaces
# vidIQ's TikTok tools answer in markdown (verified 2026-12-11), e.g.
#   **@handle** — "caption"
#      98.2M views (0.4x their median of 227.8M) · 57.5M followers · 25s · posted 2026-10-31
#      https://www.tiktok.com/@handle/video/7702859717151870222
#      **tiktok_concept**: ...
import re as _re

_ABBR = {"k": 1e3, "m": 1e6, "b": 1e9}
_HEAD = _re.compile(r"^\*\*@([A-Za-z0-9._]+)\*\*\s*[—-]\s*\"?(.*?)\"?\s*$")
_STATS = _re.compile(r"([\d.,]+[KMB]?)\s+views(?:\s*\(([\d.,]+)x their median of ([\d.,]+[KMB]?)\))?", _re.I)
_FOLL = _re.compile(r"([\d.,]+[KMB]?)\s+followers", _re.I)
_DUR = _re.compile(r"·\s*(\d+(?:\.\d+)?)s\b")
_POSTED = _re.compile(r"posted\s+(\d{4}-\d{2}-\d{2})")
_URL = _re.compile(r"https://(?:www\.)?tiktok\.com/@([A-Za-z0-9._]+)/video/(\d+)")
_FIELD = _re.compile(r"^\s*\*\*([a-z0-9_]+)\*\*:\s*(.*)$")
_SUB = _re.compile(r"^\s{4,}([a-z0-9_]+):\s*(.+)$")


def abbr_num(s: Any) -> int | None:
    if s is None:
        return None
    t = str(s).strip().replace(",", "")
    m = _re.fullmatch(r"(\d+(?:\.\d+)?)([KMBkmb]?)", t)
    if not m:
        return None
    return int(round(float(m.group(1)) * _ABBR.get(m.group(2).lower(), 1)))


def _text_of(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    if isinstance(payload, dict):
        return "\n".join(_text_of(v) for v in payload.values() if isinstance(v, (str, dict, list)))
    if isinstance(payload, list):
        return "\n".join(_text_of(v) for v in payload)
    return ""


def parse_outliers(text: str) -> list[dict]:
    """Outlier-search markdown -> one dict per post. Unknown lines are ignored; analysis fields are
    vidIQ's AI description of the video (label: AI-suggested), stats are measured by vidIQ."""
    posts: list[dict] = []
    cur: dict | None = None
    section: str | None = None
    platform = "tiktok"
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("## "):
            platform = s[3:].strip().lower()
            continue
        m = _HEAD.match(s)
        if m:
            cur = {"handle": m.group(1).lower(), "caption": m.group(2)[:2000], "platform": platform, "analysis": {}}
            posts.append(cur)
            section = None
            continue
        if cur is None:
            continue
        sm = _STATS.search(s)
        if sm and "views" in s and cur.get("views") is None:
            cur["views"] = abbr_num(sm.group(1))
            cur["outlier_score"] = float(sm.group(2).replace(",", "")) if sm.group(2) else None
            cur["creator_median"] = abbr_num(sm.group(3)) if sm.group(3) else None
            fm = _FOLL.search(s)
            cur["followers"] = abbr_num(fm.group(1)) if fm else None
            dm = _DUR.search(s)
            cur["duration_s"] = float(dm.group(1)) if dm else None
            pm = _POSTED.search(s)
            cur["posted_at"] = (dt.datetime.fromisoformat(pm.group(1)).replace(tzinfo=dt.timezone.utc) if pm else None)
            continue
        um = _URL.search(s)
        if um and not cur.get("url"):
            cur["url"], cur["video_id"] = um.group(0), um.group(2)
            continue
        fm2 = _FIELD.match(line)
        if fm2:
            key, val = fm2.group(1), fm2.group(2).strip()
            if key.endswith("_concept"):
                key = "concept"
            section = key
            if val:
                cur["analysis"][key] = val[:600]
            else:
                cur["analysis"].setdefault(key, {})
            continue
        sub = _SUB.match(line)
        if sub and section and isinstance(cur["analysis"].get(section), dict):
            cur["analysis"][section][sub.group(1)] = sub.group(2).strip()[:400]
    return [p for p in posts if p.get("video_id")]


_PROFILE_HEAD = _re.compile(r"^##\s*@([A-Za-z0-9._]+)(?:\s*[—-]\s*(.*))?$")


def parse_profile(text: str) -> dict | None:
    """Profile markdown -> {handle, nickname, followers, following, likes, videos, verified, bio_link}."""
    out: dict[str, Any] = {}
    for line in (text or "").splitlines():
        s = line.strip()
        m = _PROFILE_HEAD.match(s)
        if m and "handle" not in out:
            out["handle"], out["nickname"] = m.group(1).lower(), (m.group(2) or "").strip()[:120] or None
            continue
        if "followers" in s and "handle" in out and "followers" not in out:
            for key, pat in (("followers", r"([\d.,]+[KMB]?)\s+followers"), ("following", r"([\d.,]+[KMB]?)\s+following"),
                             ("likes", r"([\d.,]+[KMB]?)\s+likes"), ("videos", r"([\d.,]+[KMB]?)\s+videos")):
                mm = _re.search(pat, s, _re.I)
                out[key] = abbr_num(mm.group(1)) if mm else None
        if s.lower() == "verified account":
            out["verified"] = True
        if s.lower().startswith("bio link:"):
            out["bio_link"] = s.split(":", 1)[1].strip()[:300]
    if "handle" not in out:
        return None
    out.setdefault("verified", False)
    return out


def not_found(text: str) -> bool:
    return bool(_re.search(r"\b(not found|does not exist|doesn't exist|no (such )?(user|account|profile)|couldn't find|could not find)\b",
                           text or "", _re.I))


_PV_HEAD = re.compile(r"^###\s+(\d{6,30})\s+[—-]+\s+(.+)$", re.M)


def profile_videos_md(text: str) -> list[dict]:
    """vidIQ profile_videos markdown: '### <id> — 2.7M views, 763.9K likes, ..., 94s, posted 2026-12-07', URL, > caption."""
    out = []
    heads = list(_PV_HEAD.finditer(text or ""))
    for i, m in enumerate(heads):
        body = text[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        stats = m.group(2)
        def metric(name):
            mm = re.search(r"([\d.,]+[KMB]?)\s+" + name, stats)
            return abbr_num(mm.group(1)) if mm else None
        dur = re.search(r"(\d+(?:\.\d+)?)s\b", stats)
        posted = re.search(r"posted (\d{4}-\d{2}-\d{2})", stats)
        url = re.search(r"https://www\.tiktok\.com/\S+", body)
        cap = re.search(r'^>\s*"(.*?)"\s*$', body, re.S | re.M)
        out.append({"video_id": m.group(1), "views": metric("views"), "likes": metric("likes"), "comments": metric("comments"),
                    "shares": metric("shares"), "saves": metric("saves"),
                    "duration_s": float(dur.group(1)) if dur else None,
                    "caption": cap.group(1).strip() if cap else None, "url": url.group(0) if url else None,
                    "posted_at": dt.datetime.fromisoformat(posted.group(1)).replace(tzinfo=dt.timezone.utc) if posted else None,
                    "photo": "photo carousel" in stats})
    return out


def profile_video_rows(payload: Any) -> list[dict]:
    """profile_videos: JSON (handled by creator_videos) or markdown with per-video URLs."""
    rows = creator_videos(payload)
    if rows:
        return rows
    md = profile_videos_md(_text_of(payload))
    if md:
        return md
    out = []
    for p in parse_outliers(_text_of(payload)):
        out.append({"video_id": p["video_id"], "views": p.get("views"), "likes": None, "comments": None, "shares": None,
                    "saves": None, "duration_s": p.get("duration_s"), "caption": p.get("caption"), "url": p.get("url"),
                    "posted_at": p.get("posted_at")})
    return out
