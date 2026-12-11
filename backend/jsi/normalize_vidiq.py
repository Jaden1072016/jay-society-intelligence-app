"""vidIQ TikTok creator payloads -> CompetitorVideoSnapshot rows.

The exact field names on the API-key surface are verified on first production run; this normalizer
accepts the common aliases and leaves anything unrecognized as None. Raw payloads are kept 90 days so
rows can be re-derived if the mapping changes.
"""
from __future__ import annotations

import datetime as dt
import json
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
