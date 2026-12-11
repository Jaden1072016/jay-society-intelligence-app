"""Publishing packages and the approval state machine (spec section 11).

uploaded -> researched -> edited -> rendered -> awaiting_approval -> approved -> queued -> dispatching
  -> provider_accepted | needs_manual_finish | failed | unknown -> confirmed_published

Approval binds to `package_hash` = sha256(video bytes hash, caption, hashtags, sound, schedule, action).
Any change to those after approval voids it (state returns to awaiting_approval).
Dispatch: only the "manual" action exists. At the scheduled time the package moves to
needs_manual_finish (download + copy caption + post in the TikTok app). Provider publishing
(draft-to-inbox / direct post) is NOT wired: those actions are refused, and no TikTok write tool is
on any allowlist. Enabling them needs a separate, owner-approved change.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

from sqlalchemy import select

from .. import intel, seed
from ..models import ContentPackage, MediaAsset, OwnVideo, RadarIdea

UTC = dt.timezone.utc
ET = ZoneInfo("America/New_York")

STATES = ["uploaded", "researched", "edited", "rendered", "awaiting_approval", "approved", "queued", "dispatching",
          "provider_accepted", "needs_manual_finish", "failed", "unknown", "confirmed_published", "archived"]
PRE = {"uploaded", "researched", "edited", "rendered"}
TRANSITIONS: dict[str, set[str]] = {
    "uploaded": {"researched", "edited", "rendered", "awaiting_approval", "archived"},
    "researched": {"edited", "rendered", "awaiting_approval", "archived"},
    "edited": {"rendered", "awaiting_approval", "researched", "archived"},
    "rendered": {"edited", "awaiting_approval", "archived"},
    "awaiting_approval": {"approved", "edited", "archived"},
    "approved": {"queued", "awaiting_approval", "archived"},
    "queued": {"dispatching", "awaiting_approval", "archived"},
    "dispatching": {"provider_accepted", "needs_manual_finish", "failed", "unknown"},
    "provider_accepted": {"confirmed_published", "unknown"},
    "needs_manual_finish": {"confirmed_published", "awaiting_approval", "archived"},
    "failed": {"awaiting_approval", "archived"},
    "unknown": {"confirmed_published", "awaiting_approval", "archived"},
    "confirmed_published": {"archived"},
    "archived": set(),
}
ACTIONS = {"manual"}  # draft_inbox / direct_post intentionally absent
HASHED_FIELDS = ("caption", "hashtags", "sound", "scheduled_for", "action")


class TransitionError(ValueError):
    pass


def now() -> dt.datetime:
    return dt.datetime.now(UTC)


def move(p: ContentPackage, to: str, by: str = "owner", note: str = "") -> None:
    if to not in TRANSITIONS.get(p.state, set()):
        raise TransitionError(f"Cannot go from {p.state} to {to}")
    p.history = list(p.history or []) + [{"at": now().isoformat(), "from": p.state, "to": to, "by": by, "note": note[:300]}]
    p.state = to


def video_hash(db, p: ContentPackage) -> str | None:
    aid = p.render_asset_id or p.source_asset_id
    a = db.get(MediaAsset, aid) if aid else None
    return a.sha256 if a else None


def compute_hash(db, p: ContentPackage) -> str:
    body = {"video": video_hash(db, p), "caption": p.caption or "",
            "hashtags": [h.get("tag") if isinstance(h, dict) else h for h in (p.hashtags or [])],
            "sound": (p.sound or {}).get("id") or (p.sound or {}).get("name"),
            "scheduled_for": p.scheduled_for.astimezone(UTC).isoformat() if p.scheduled_for else None, "action": p.action}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def on_edit(db, p: ContentPackage, by: str = "owner") -> None:
    """Call after changing any hashed field: refresh the hash and void a stale approval."""
    p.package_hash = compute_hash(db, p)
    if p.approved_hash and p.approved_hash != p.package_hash:
        p.approved_hash, p.approved_at = None, None
        if p.state in ("approved", "queued"):
            move(p, "awaiting_approval", by, "package changed after approval; approve again")


def request_approval(db, p: ContentPackage) -> None:
    if not (p.render_asset_id or p.source_asset_id):
        raise TransitionError("Add a video first")
    if not (p.caption or "").strip():
        raise TransitionError("Add a caption first")
    p.package_hash = compute_hash(db, p)
    move(p, "awaiting_approval")


def approve(db, p: ContentPackage, shown_hash: str) -> None:
    """The owner approves exactly what they were shown: the hash from the review screen must match."""
    current = compute_hash(db, p)
    if shown_hash != current:
        raise TransitionError("The package changed since you reviewed it; review it again")
    if p.action not in ACTIONS:
        raise TransitionError("Only manual posting is enabled")
    move(p, "approved", "owner", f"approved hash {current[:12]}")
    p.package_hash = p.approved_hash = current
    p.approved_at = now()


def queue(db, p: ContentPackage) -> None:
    if p.approved_hash != compute_hash(db, p):
        raise TransitionError("Approval no longer matches this package")
    if not p.scheduled_for:
        raise TransitionError("Pick a time first")
    move(p, "queued")


def dispatch_due(db, at: dt.datetime | None = None) -> list[int]:
    """Move due queued packages forward. Manual action only: never calls a provider."""
    at = at or now()
    moved = []
    for p in db.scalars(select(ContentPackage).where(ContentPackage.state == "queued", ContentPackage.scheduled_for <= at)):
        if p.approved_hash != compute_hash(db, p):
            move(p, "awaiting_approval", "system", "changed after approval")
            continue
        move(p, "dispatching", "system")
        if p.action == "manual":
            p.dispatch = {"mode": "manual", "at": at.isoformat(),
                          "instructions": "Download the video, open TikTok, paste the caption, add the sound, post."}
            move(p, "needs_manual_finish", "system", "time to post manually")
        else:  # unreachable while ACTIONS == {"manual"}
            p.dispatch = {"mode": p.action, "refused": "provider publishing is not enabled"}
            move(p, "failed", "system", "provider publishing is not enabled")
        moved.append(p.id)
    return moved


def reconcile_published(db) -> list[int]:
    """Match packages waiting on a manual post to new posts seen by the collector (caption similarity)."""
    done = []
    for p in db.scalars(select(ContentPackage).where(ContentPackage.state.in_(("needs_manual_finish", "provider_accepted", "unknown")))):
        since = (p.scheduled_for or p.created_at) - dt.timedelta(hours=6)
        best, best_r = None, 0.0
        for v in db.scalars(select(OwnVideo).where(OwnVideo.create_time >= since)):
            r = SequenceMatcher(None, _core(p.caption), _core(v.caption)).ratio()
            if r > best_r:
                best, best_r = v, r
        if best is not None and best_r >= 0.6:
            p.published_item_id = best.item_id
            move(p, "confirmed_published", "system", f"matched post {best.item_id} (caption match {best_r:.2f})")
            done.append(p.id)
    return done


def _core(s: str | None) -> str:
    import re
    return re.sub(r"#\w+|\s+", " ", (s or "").lower()).strip()


def next_slot(hhmm: str | None, after: dt.datetime | None = None) -> dt.datetime | None:
    if not hhmm:
        return None
    after = (after or now()).astimezone(ET)
    h, m = (int(x) for x in hhmm.split(":"))
    t = after.replace(hour=h, minute=m, second=0, microsecond=0)
    if t <= after + dt.timedelta(minutes=20):
        t += dt.timedelta(days=1)
    return t.astimezone(UTC)


def draft_from_research(db, category: str | None, idea: RadarIdea | None = None) -> dict:
    """Research-backed defaults for a new package: caption draft, hashtags, sound, time, evidence."""
    cats = seed.get_setting(db, "categories") or {}
    cat = (idea.category if idea else None) or category or "general"
    seeds = (cats.get(cat) or {}).get("seeds", [])
    kws = [k for k in intel.keyword_scores(db) if k["category"] == cat][:5]
    timing = intel.posting_times(db, seed.get_setting(db, "posting_slots_et") or [])
    slot = (idea.post_time_et if idea else None) or timing.get("best_window_et") or (timing.get("experiment_slots_et") or [None])[0]
    main_kw = kws[0]["keyword"] if kws else (seeds[0] if seeds else "")
    caption = ((idea.title if idea and idea.kind != "breakout_format" else "") or (f"{main_kw}" if main_kw else "")).strip()
    hashtags = (idea.hashtags if idea and idea.hashtags else intel.hashtag_set(db, cat, seeds))
    evidence = (idea.evidence if idea else []) or []
    return {
        "category": cat, "caption": caption[:300], "hashtags": hashtags, "sound": idea.sound if idea else None,
        "scheduled_for": next_slot(slot), "slot_et": slot,
        "research": {"keywords": [{"keyword": k["keyword"], "score": k["score"]} for k in kws],
                     "timing": {"best_window_et": timing.get("best_window_et"), "basis": (timing.get("activity_timezone") or {}).get("used")},
                     "evidence": evidence[:8], "idea_id": idea.id if idea else None,
                     "notes": ["Put the main keyword in the caption and say it in the first seconds (TikTok search).",
                               "Hashtags: 1 broad, 2 mid, 2 niche + #jaysociety (sizes measured from TikTok)."]},
    }
