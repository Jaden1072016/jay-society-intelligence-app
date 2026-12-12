"""Media retention on the persistent volume.

  * originals (uploads): never deleted automatically. Only the owner can delete one, explicitly.
  * finished exports: a render that a package uses is kept; renders of approved, queued or posted packages are
    marked "keep" (the exact approved video stays available).
  * superseded renders (no package points at them any more) are deleted after SUPERSEDED_DAYS: they are
    intermediate results that can be re-rendered from the original.
  * scratch files (partial uploads, in-progress renders) are deleted after a few hours.
Runs in jsi-app (the only service with the volume): at startup and after each render.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from ..logging_setup import log
from ..models import ContentPackage, MediaAsset
from . import storage

UTC = dt.timezone.utc
SUPERSEDED_DAYS = 3
KEEP_STATES = {"approved", "queued", "dispatching", "needs_manual_finish", "provider_accepted", "unknown",
               "confirmed_published"}


def maintain(db, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(UTC)
    out = {"temp_files": storage.clean_temp(), "superseded_renders": 0, "kept": 0, "missing": 0}
    in_use = {}
    for p in db.scalars(select(ContentPackage).where(ContentPackage.render_asset_id.is_not(None))):
        in_use[p.render_asset_id] = p.state
    for a in db.scalars(select(MediaAsset).where(MediaAsset.status.not_in(("deleted", "expired")))):
        path = storage.path_for(a.storage_key)
        if not path.exists():
            if a.status != "missing":
                a.status = "missing"
                out["missing"] += 1
            continue
        if a.kind == "upload":
            a.retention, a.expires_at = "keep", None  # originals: never automatic
            continue
        state = in_use.get(a.id)
        if state in KEEP_STATES:
            if a.retention != "keep":
                a.retention = "keep"
                out["kept"] += 1
            continue
        if state is None and a.retention != "keep":
            age = now - (a.created_at or now)
            if age >= dt.timedelta(days=SUPERSEDED_DAYS):
                storage.delete(a.storage_key)
                a.status = "deleted"
                out["superseded_renders"] += 1
    db.flush()
    cap = storage.capacity()
    out["storage_pct"] = cap["pct"]
    if cap["level"] != "ok":
        log("studio", "storage warning", level=cap["level"], pct=cap["pct"])
    return out
