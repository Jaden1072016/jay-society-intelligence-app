"""Phase 3-7 routes: research (credit plan, breakouts, inspiration, handle checks), data health,
studio (uploads, packages, humanizer, clips, approvals) and the algorithm lab. All owner-only."""
from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from .. import health as health_mod, research, seed
from ..db import get_db, session_scope
from ..logging_setup import log
from ..models import AuditEvent, BreakoutPost, Creator, InspirationAnalysis
from ..providers import adapters
from ..providers.mcp_client import ToolRefused
from ..security import Owner, require_owner

router = APIRouter()
UTC = dt.timezone.utc
_vidiq_lock = asyncio.Lock()  # one on-demand vidIQ action at a time


def _iso(v):
    return v.isoformat() if v else None


def _need_confirm(confirm: bool, cost: int) -> None:
    if not confirm:
        raise HTTPException(400, f"This uses {cost} vidIQ credits. Confirm to continue.")


def _check_affordable(db: Session, cost: int) -> None:
    plan = research.credit_plan(db)
    if not plan["enabled"]:
        raise HTTPException(409, "vidIQ spending is turned off in Settings")
    if plan["on_demand_available"] < cost:
        raise HTTPException(409, f"Not enough vidIQ credits left within your caps today ({plan['on_demand_available']} available)")


# ------------------------------------------------------------------------------ credits & health
@router.get("/api/credits/plan")
def credits_plan(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return research.credit_plan(db)


@router.get("/api/health/data")
def data_health(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return health_mod.report(db)


# ------------------------------------------------------------------------------ breakouts
@router.get("/api/breakouts")
def breakouts(category: str | None = None, source: str | None = None, max_followers: int | None = None,
              owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    q = select(BreakoutPost).where(BreakoutPost.observed_at >= dt.datetime.now(UTC) - dt.timedelta(days=60))
    if category:
        q = q.where(BreakoutPost.query_key == category)
    if source in ("topic", "creator", "adhoc"):
        q = q.where(BreakoutPost.source == source)
    if max_followers:
        q = q.where(BreakoutPost.followers <= max_followers)
    rows = db.scalars(q.order_by(desc(BreakoutPost.outlier_score)).limit(300)).all()
    seen, out = set(), []
    for r in rows:
        if r.video_id in seen:
            continue
        seen.add(r.video_id)
        out.append(research.breakout_dict(r))
    st = (seed.get_setting(db, "vidiq_research_state") or {}).get("topics", {})
    return {"posts": out[:120], "researched": st}


class SearchIn(BaseModel):
    query: str = Field(min_length=3, max_length=300)
    category: str | None = Field(default=None, max_length=40)
    confirm: bool = False


@router.post("/api/breakouts/search")
async def breakout_search(body: SearchIn, owner: Owner = Depends(require_owner)):
    _need_confirm(body.confirm, research.CALL)
    with session_scope() as db:
        _check_affordable(db, research.CALL)
        cats = seed.get_setting(db, "categories") or {}
    cat = body.category if body.category in cats else next(iter(cats), "general")
    if _vidiq_lock.locked():
        raise HTTPException(409, "Another vidIQ request is running")
    async with _vidiq_lock:
        key = research.adhoc_key(body.query)
        try:
            async with adapters.vidiq(None) as p:
                r = await research.topic_research(p, cat, query_key=key, query=body.query)
        except ToolRefused as e:
            raise HTTPException(409, f"Refused by budget guard: {str(e)[:160]}")
    with session_scope() as db:
        rows = db.scalars(select(BreakoutPost).where(BreakoutPost.query_key == key)
                          .order_by(desc(BreakoutPost.outlier_score))).all()
        db.add(AuditEvent(actor="owner", action="vidiq_adhoc_search", target=key, details={"posts": len(rows)}))
        return {**r, "posts": [research.breakout_dict(x) for x in rows]}


# ------------------------------------------------------------------------------ watchlist checks
@router.post("/api/creators/{cid}/verify")
async def creator_verify(cid: int, confirm: bool = False, owner: Owner = Depends(require_owner)):
    _need_confirm(confirm, research.CALL)
    with session_scope() as db:
        c = db.get(Creator, cid)
        if not c:
            raise HTTPException(404, "Not found")
        handle = c.handle
        _check_affordable(db, research.CALL)
    async with _vidiq_lock:
        try:
            async with adapters.vidiq(None) as p:
                return await research.verify_handle(p, handle)
        except ToolRefused as e:
            raise HTTPException(409, f"Refused by budget guard: {str(e)[:160]}")


# ------------------------------------------------------------------------------ inspiration analyzer
class InspireIn(BaseModel):
    url: str = Field(min_length=10, max_length=400)
    confirm: bool = False


def _insp(a: InspirationAnalysis, full: bool = False) -> dict:
    d = {"id": a.id, "url": a.url, "status": a.status, "category": a.category, "summary": a.summary, "error": a.error,
         "created_at": _iso(a.created_at)}
    if full:
        d["text"] = a.text
    return d


@router.get("/api/inspiration")
def inspiration_list(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return [_insp(a) for a in db.scalars(select(InspirationAnalysis).order_by(desc(InspirationAnalysis.created_at)).limit(50))]


@router.get("/api/inspiration/{aid}")
def inspiration_get(aid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    a = db.get(InspirationAnalysis, aid)
    if not a:
        raise HTTPException(404, "Not found")
    return _insp(a, full=True)


@router.post("/api/inspiration")
async def inspiration_new(body: InspireIn, background: BackgroundTasks, owner: Owner = Depends(require_owner)):
    url = body.url.strip()
    if not research.valid_short_url(url):
        raise HTTPException(422, "Paste a full TikTok, Instagram Reel or YouTube Shorts link")
    _need_confirm(body.confirm, research.WATCH_COST)
    with session_scope() as db:
        _check_affordable(db, research.WATCH_COST)
        a = InspirationAnalysis(url=url, status="pending")
        import re
        m = re.search(r"/video/(\d+)", url)
        a.video_id = m.group(1) if m else None
        h = re.search(r"tiktok\.com/@([A-Za-z0-9._]+)", url)
        a.handle = h.group(1).lower() if h else None
        db.add(a)
        db.flush()
        aid = a.id

    async def go():
        async with _vidiq_lock:
            try:
                async with adapters.vidiq(None) as p:
                    await research.analyze_inspiration(p, aid)
            except Exception as e:  # noqa: BLE001
                log("research", "inspiration failed", error=type(e).__name__)
                with session_scope() as db:
                    a = db.get(InspirationAnalysis, aid)
                    a.status, a.error = "failed", f"{type(e).__name__}: {str(e)[:200]}"

    background.add_task(go)
    return {"id": aid, "status": "pending"}


# ============================================================================== studio (Phase 4-6)
from pathlib import Path  # noqa: E402

from fastapi import Request  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402

from .. import lab  # noqa: E402
from ..config import get_settings  # noqa: E402
from ..models import ClipCandidate, ContentPackage, Experiment, MediaAsset, RadarIdea, Setting  # noqa: E402
from ..studio import humanizer, media, packages as P, storage  # noqa: E402

_media_lock = asyncio.Lock()
ALLOWED_TYPES = {"video/mp4": ".mp4", "video/quicktime": ".mov", "video/x-m4v": ".m4v", "video/webm": ".webm"}


def _processing_enabled(db: Session) -> bool:
    row = db.get(Setting, "media_processing_enabled")
    return bool(row and row.value is True)


def _asset(a: MediaAsset, db: Session, full: bool = False) -> dict:
    d = {"id": a.id, "kind": a.kind, "filename": a.filename, "size_bytes": a.size_bytes, "status": a.status,
         "probe": a.probe, "created_at": _iso(a.created_at), "expires_at": _iso(a.expires_at), "parent_id": a.parent_id,
         "file_url": f"/api/studio/assets/{a.id}/file"}
    if full:
        an = a.analysis or {}
        d["analysis"] = {k: an.get(k) for k in ("integrated_lufs_est", "silence_share", "cuts_per_s", "advice")}
        d["clips"] = [{"id": c.id, "start_s": c.start_s, "end_s": c.end_s, "score": c.score, "components": c.components,
                       "reasons": c.reasons, "status": c.status}
                      for c in db.scalars(select(ClipCandidate).where(ClipCandidate.asset_id == a.id).order_by(desc(ClipCandidate.score)))]
    return d


@router.get("/api/studio/status")
def studio_status(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    s = get_settings()
    from .. import budget
    ai = db.get(budget.Budget, "anthropic")
    return {"ffmpeg": media.available(), "processing_enabled": _processing_enabled(db),
            "storage_persistent": s.storage_persistent, "storage_used_bytes": storage.usage_bytes(),
            "upload_max_mb": s.upload_max_mb, "retention_days": s.upload_retention_days,
            "humanizer_ai": humanizer.ai_available(), "humanizer_model": s.humanizer_model if humanizer.ai_available() else None,
            "humanizer_cap": ai.monthly_cap if ai else s.humanizer_monthly_calls,
            "humanizer_used": budget.usage_since(db, "anthropic", budget._month_start(dt.datetime.now(UTC))) if ai else 0,
            "publishing": {"actions": sorted(P.ACTIONS), "provider_publishing": False,
                           "note": "Posting is manual: JSI prepares and schedules, you post in the TikTok app."}}


@router.put("/api/studio/uploads")
async def upload(request: Request, filename: str, category: str | None = None, owner: Owner = Depends(require_owner)):
    s = get_settings()
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype not in ALLOWED_TYPES:
        raise HTTPException(415, "Upload an MP4, MOV, M4V or WebM video")
    clen = int(request.headers.get("content-length") or 0)
    max_bytes = s.upload_max_mb * 1024 * 1024
    if clen > max_bytes:
        raise HTTPException(413, f"Max {s.upload_max_mb} MB")
    try:
        key, sha, size = await storage.put_stream(request.stream(), ALLOWED_TYPES[ctype], max_bytes)
    except storage.TooLarge:
        raise HTTPException(413, f"Max {s.upload_max_mb} MB")
    if size == 0:
        storage.delete(key)
        raise HTTPException(422, "Empty upload")
    info = None
    if media.available():
        try:
            info = await asyncio.to_thread(media.probe, storage.path_for(key))
        except ValueError as e:
            storage.delete(key)
            raise HTTPException(422, str(e))
    safe_name = "".join(c for c in filename if c.isalnum() or c in " ._-")[:120] or "video"
    with session_scope() as db:
        a = MediaAsset(kind="upload", filename=safe_name, content_type=ctype, size_bytes=size, sha256=sha, storage_key=key,
                       probe=info, status="stored",
                       expires_at=dt.datetime.now(UTC) + dt.timedelta(days=s.upload_retention_days))
        db.add(a)
        db.flush()
        draft = P.draft_from_research(db, category)
        p = ContentPackage(title=safe_name.rsplit(".", 1)[0][:200], category=draft["category"], source_asset_id=a.id,
                           caption=draft["caption"], hashtags=draft["hashtags"], sound=draft["sound"],
                           scheduled_for=draft["scheduled_for"], research=draft["research"], state="uploaded", history=[])
        db.add(p)
        db.flush()
        P.move(p, "researched", "system", "research defaults attached")
        P.on_edit(db, p, "system")
        db.add(AuditEvent(actor="owner", action="upload", target=str(a.id), details={"bytes": size}))
        return {"asset": _asset(a, db), "package_id": p.id}


@router.get("/api/studio/assets/{aid}")
def asset_get(aid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    a = db.get(MediaAsset, aid)
    if not a:
        raise HTTPException(404, "Not found")
    return _asset(a, db, full=True)


@router.get("/api/studio/assets/{aid}/file")
def asset_file(aid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    a = db.get(MediaAsset, aid)
    if not a or a.status == "expired":
        raise HTTPException(404, "Not found")
    path = storage.path_for(a.storage_key)
    if not path.exists():
        raise HTTPException(410, "File is no longer stored (temporary storage was reset)")
    return FileResponse(path, media_type=a.content_type, filename=a.filename,
                        headers={"Cache-Control": "private, no-store"})


def _comparable_profile(db: Session, category: str | None):
    rows = research.comparables_for(db, category, category or "", limit=20)
    return media.comparable_profile(rows)


@router.post("/api/studio/assets/{aid}/analyze")
async def asset_analyze(aid: int, background: BackgroundTasks, owner: Owner = Depends(require_owner)):
    with session_scope() as db:
        if not _processing_enabled(db):
            raise HTTPException(409, "Video processing is off. Turn it on in Studio (uses this app's CPU).")
        a = db.get(MediaAsset, aid)
        if not a:
            raise HTTPException(404, "Not found")
        pkg = db.scalar(select(ContentPackage).where(ContentPackage.source_asset_id == aid))
        category = pkg.category if pkg else None
        key, info = a.storage_key, a.probe
        comps = _comparable_profile(db, category)
    if not media.available():
        raise HTTPException(503, "FFmpeg is not available on this service")
    if _media_lock.locked():
        raise HTTPException(409, "Another video is processing")

    async def go():
        async with _media_lock:
            try:
                path = storage.path_for(key)
                inf = info or await asyncio.to_thread(media.probe, path)
                an = await asyncio.to_thread(media.analyze, path, inf)
                an["advice"] = media.enhancement_advice(inf, an, category)
                clips = media.score_clips(an, inf["duration"], category or "general", comps)
                with session_scope() as db:
                    a = db.get(MediaAsset, aid)
                    a.probe, a.analysis, a.status = inf, an, "analyzed"
                    for c in db.scalars(select(ClipCandidate).where(ClipCandidate.asset_id == aid, ClipCandidate.status == "suggested")):
                        db.delete(c)
                    for c in clips:
                        db.add(ClipCandidate(asset_id=aid, start_s=c["start_s"], end_s=c["end_s"], score=c["score"],
                                             components=c["components"], reasons=c["reasons"]))
            except Exception as e:  # noqa: BLE001
                log("studio", "analyze failed", error=type(e).__name__, detail=str(e)[:200])
                with session_scope() as db:
                    db.get(MediaAsset, aid).status = "failed"

    background.add_task(go)
    return {"started": True}


def _pkg(p: ContentPackage, db: Session) -> dict:
    src = db.get(MediaAsset, p.source_asset_id) if p.source_asset_id else None
    rnd = db.get(MediaAsset, p.render_asset_id) if p.render_asset_id else None
    return {"id": p.id, "title": p.title, "category": p.category, "state": p.state, "caption": p.caption,
            "caption_versions": p.caption_versions, "hashtags": p.hashtags, "sound": p.sound, "research": p.research,
            "scheduled_for": _iso(p.scheduled_for), "action": p.action, "edit_spec": p.edit_spec,
            "package_hash": p.package_hash, "approved": bool(p.approved_hash and p.approved_hash == p.package_hash),
            "approved_at": _iso(p.approved_at), "dispatch": p.dispatch, "published_item_id": p.published_item_id,
            "history": p.history, "source": _asset(src, db) if src else None, "render": _asset(rnd, db) if rnd else None,
            "allowed": sorted(P.TRANSITIONS.get(p.state, set())), "updated_at": _iso(p.updated_at)}


def _get_pkg(db: Session, pid: int) -> ContentPackage:
    p = db.get(ContentPackage, pid)
    if not p:
        raise HTTPException(404, "Not found")
    return p


@router.get("/api/studio/packages")
def packages_list(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    P.dispatch_due(db)
    rows = db.scalars(select(ContentPackage).where(ContentPackage.state != "archived")
                      .order_by(desc(ContentPackage.updated_at)).limit(100)).all()
    return [_pkg(p, db) for p in rows]


class PackageIn(BaseModel):
    idea_id: int | None = None
    category: str | None = Field(default=None, max_length=40)
    title: str | None = Field(default=None, max_length=200)


@router.post("/api/studio/packages")
def package_new(body: PackageIn, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    idea = db.get(RadarIdea, body.idea_id) if body.idea_id else None
    draft = P.draft_from_research(db, body.category, idea)
    p = ContentPackage(title=(body.title or (idea.title if idea else "New video"))[:200], category=draft["category"],
                       idea_id=idea.id if idea else None, caption=draft["caption"], hashtags=draft["hashtags"],
                       sound=draft["sound"], scheduled_for=draft["scheduled_for"], research=draft["research"],
                       state="uploaded", history=[])
    db.add(p)
    db.flush()
    P.move(p, "researched", "system", "research defaults attached")
    P.on_edit(db, p, "system")
    return _pkg(p, db)


@router.get("/api/studio/packages/{pid}")
def package_get(pid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    P.dispatch_due(db)
    return _pkg(_get_pkg(db, pid), db)


class PackagePatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    caption: str | None = Field(default=None, max_length=2200)
    hashtags: list[Any] | None = Field(default=None, max_length=30)
    sound: dict | None = None
    scheduled_for: dt.datetime | None = None
    category: str | None = Field(default=None, max_length=40)
    edit_spec: dict | None = None


@router.patch("/api/studio/packages/{pid}")
def package_patch(pid: int, body: PackagePatch, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    p = _get_pkg(db, pid)
    if p.state in ("dispatching", "confirmed_published", "archived"):
        raise HTTPException(409, f"Cannot edit a package that is {p.state.replace('_', ' ')}")
    data = body.model_dump(exclude_unset=True)
    if "hashtags" in data and data["hashtags"] is not None:
        tags = []
        for h in data["hashtags"]:
            t = (h.get("tag") if isinstance(h, dict) else str(h)).strip()
            t = "#" + t.lstrip("#")
            if not re_tag(t):
                raise HTTPException(422, f"Not a valid hashtag: {t[:40]}")
            tags.append({"tag": t, **({k: h.get(k) for k in ("posts", "views", "size")} if isinstance(h, dict) else {})})
        data["hashtags"] = tags
    if "scheduled_for" in data and data["scheduled_for"] is not None:
        if data["scheduled_for"].tzinfo is None:
            raise HTTPException(422, "Include a timezone")
        if data["scheduled_for"] < dt.datetime.now(UTC) - dt.timedelta(minutes=5):
            raise HTTPException(422, "Pick a time in the future")
    if "caption" in data and data["caption"] is not None and data["caption"] != p.caption:
        p.caption_versions = (list(p.caption_versions or []) + [{"text": data["caption"], "by": "owner",
                                                                  "at": dt.datetime.now(UTC).isoformat()}])[-20:]
    for k, v in data.items():
        setattr(p, k, v)
    if "edit_spec" in data and p.state in ("uploaded", "researched", "rendered"):
        P.move(p, "edited")
    P.on_edit(db, p)
    return _pkg(p, db)


def re_tag(t: str) -> bool:
    import re
    return bool(re.fullmatch(r"#[A-Za-z0-9_À-ɏ]{1,60}", t))


class HumanizeIn(BaseModel):
    mode: str = Field(default="rules", pattern="^(rules|ai)$")
    text: str | None = Field(default=None, max_length=2200)


@router.post("/api/studio/packages/{pid}/humanize")
async def package_humanize(pid: int, body: HumanizeIn, owner: Owner = Depends(require_owner)):
    with session_scope() as db:
        p = _get_pkg(db, pid)
        text, ctx = body.text or p.caption or "", f"category: {p.category}; title: {p.title}"
    if not text.strip():
        raise HTTPException(422, "Write a caption first")
    if body.mode == "rules":
        return humanizer.rules(text)
    return await humanizer.ai_rewrite(text, ctx)


class RenderIn(BaseModel):
    clip_id: int | None = None
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, gt=0)
    enhance: list[str] = Field(default_factory=list, max_length=6)
    frame: str = Field(default="fill", pattern="^(fill|fit)$")
    jumpcut: bool = False


@router.post("/api/studio/packages/{pid}/render")
async def package_render(pid: int, body: RenderIn, background: BackgroundTasks, owner: Owner = Depends(require_owner)):
    bad = set(body.enhance) - {"loudnorm", "sharpen", "color", "denoise"}
    if bad:
        raise HTTPException(422, f"Unknown enhancement: {sorted(bad)[0]}")
    with session_scope() as db:
        if not _processing_enabled(db):
            raise HTTPException(409, "Video processing is off. Turn it on in Studio (uses this app's CPU).")
        p = _get_pkg(db, pid)
        a = db.get(MediaAsset, p.source_asset_id) if p.source_asset_id else None
        if not a:
            raise HTTPException(409, "Upload a video first")
        info = a.probe
        if not info:
            raise HTTPException(409, "Video has not been probed yet")
        start, end = body.start_s or 0.0, body.end_s or info["duration"]
        if body.clip_id:
            c = db.get(ClipCandidate, body.clip_id)
            if not c or c.asset_id != a.id:
                raise HTTPException(404, "Clip not found")
            start, end = c.start_s, c.end_s
            c.status = "kept"
        if end <= start or end > info["duration"] + 0.5:
            raise HTTPException(422, "Invalid clip range")
        spec = {"start_s": start, "end_s": end, "enhance": body.enhance, "frame": body.frame, "jumpcut": body.jumpcut}
        if body.jumpcut and a.analysis:
            spec["segments"] = media.silence_cut_segments(start, end, [tuple(x) for x in a.analysis.get("silences") or []])
        p.edit_spec = spec
        if p.state in ("uploaded", "researched", "rendered"):
            P.move(p, "edited")
        src_key, src_id, fname = a.storage_key, a.id, a.filename
    if _media_lock.locked():
        raise HTTPException(409, "Another video is processing")

    async def go():
        async with _media_lock:
            key = storage.new_key(".mp4")
            try:
                out = storage.path_for(key)
                pinfo = await asyncio.to_thread(media.render, storage.path_for(src_key), out, spec, info)
                sha = await asyncio.to_thread(storage.sha256_file, out)
                with session_scope() as db:
                    r = MediaAsset(kind="render", parent_id=src_id, filename=f"jsi-{pid}-{fname.rsplit('.', 1)[0]}.mp4"[:200],
                                   content_type="video/mp4", size_bytes=out.stat().st_size, sha256=sha, storage_key=key,
                                   probe=pinfo, status="stored",
                                   expires_at=dt.datetime.now(UTC) + dt.timedelta(days=get_settings().upload_retention_days))
                    db.add(r)
                    db.flush()
                    p = db.get(ContentPackage, pid)
                    p.render_asset_id = r.id
                    if p.state == "edited":
                        P.move(p, "rendered", "system")
                    P.on_edit(db, p, "system")
            except Exception as e:  # noqa: BLE001
                storage.delete(key)
                log("studio", "render failed", error=type(e).__name__, detail=str(e)[:200])
                with session_scope() as db:
                    p = db.get(ContentPackage, pid)
                    p.history = list(p.history or []) + [{"at": dt.datetime.now(UTC).isoformat(), "from": p.state,
                                                          "to": p.state, "by": "system", "note": f"render failed: {type(e).__name__}"}]

    background.add_task(go)
    return {"started": True, "spec": spec}


class ApproveIn(BaseModel):
    package_hash: str = Field(min_length=64, max_length=64)


def _transition(pid: int, fn, db: Session):
    p = _get_pkg(db, pid)
    try:
        fn(p)
    except P.TransitionError as e:
        raise HTTPException(409, str(e))
    db.add(AuditEvent(actor="owner", action=f"package_{p.state}", target=str(pid), details={"hash": (p.package_hash or "")[:16]}))
    return _pkg(p, db)


@router.post("/api/studio/packages/{pid}/request-approval")
def package_request_approval(pid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return _transition(pid, lambda p: P.request_approval(db, p), db)


@router.get("/api/studio/packages/{pid}/review")
def package_review(pid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    """Exactly what will be approved. The client sends back `package_hash` to approve."""
    p = _get_pkg(db, pid)
    h = P.compute_hash(db, p)
    vid = db.get(MediaAsset, p.render_asset_id or p.source_asset_id) if (p.render_asset_id or p.source_asset_id) else None
    return {"package_hash": h, "video": _asset(vid, db) if vid else None, "caption": p.caption, "hashtags": p.hashtags,
            "sound": p.sound, "scheduled_for": _iso(p.scheduled_for), "action": p.action,
            "action_text": "You post it yourself in the TikTok app at the scheduled time. JSI will not post for you."}


@router.post("/api/studio/packages/{pid}/approve")
def package_approve(pid: int, body: ApproveIn, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return _transition(pid, lambda p: P.approve(db, p, body.package_hash), db)


@router.post("/api/studio/packages/{pid}/queue")
def package_queue(pid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return _transition(pid, lambda p: P.queue(db, p), db)


@router.post("/api/studio/packages/{pid}/unapprove")
def package_unapprove(pid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    def fn(p):
        P.move(p, "awaiting_approval", "owner", "approval withdrawn")
        p.approved_hash, p.approved_at = None, None
    return _transition(pid, fn, db)


@router.post("/api/studio/packages/{pid}/mark-posted")
def package_mark_posted(pid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return _transition(pid, lambda p: P.move(p, "confirmed_published", "owner", "owner says it is posted"), db)


@router.post("/api/studio/packages/{pid}/archive")
def package_archive(pid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return _transition(pid, lambda p: P.move(p, "archived", "owner"), db)


# ============================================================================== lab & performance
@router.get("/api/lab")
def lab_overview(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    lab.run_all(db)
    exps = db.scalars(select(Experiment).where(Experiment.status != "archived").order_by(Experiment.id)).all()
    return {"experiments": [{"id": e.id, "key": e.key, "title": e.title, "hypothesis": e.hypothesis, "variable": e.variable,
                             "arms": e.arms, "status": e.status, "result": e.result, "source": e.source,
                             "min_per_arm": e.min_per_arm} for e in exps],
            "attribution": lab.attribution(db)}


class ExperimentIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    hypothesis: str = Field(min_length=3, max_length=1000)
    variable: str = Field(pattern="^(post_hour_et|duration|category)$")
    arms: list[dict] = Field(min_length=2, max_length=2)
    min_per_arm: int = Field(default=5, ge=3, le=50)


@router.post("/api/lab/experiments")
def lab_new(body: ExperimentIn, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    import re
    arms = []
    for a in body.arms:
        key = re.sub(r"[^a-z0-9_]", "", str(a.get("key", "")).lower())[:20]
        if not key:
            raise HTTPException(422, "Each arm needs a key")
        arm = {"key": key, "label": str(a.get("label") or key)[:60]}
        if body.variable == "post_hour_et":
            hours = [int(h) for h in a.get("hours", []) if isinstance(h, int) and 0 <= h <= 23]
            if not hours:
                raise HTTPException(422, "Give hours 0-23 for each arm")
            arm["hours"] = hours
        elif body.variable == "duration":
            arm["min"], arm["max"] = float(a.get("min", 0)), float(a.get("max", 10_000))
        arms.append(arm)
    key = "owner_" + re.sub(r"[^a-z0-9]+", "_", body.title.lower())[:40]
    if db.scalar(select(Experiment).where(Experiment.key == key)):
        raise HTTPException(409, "An experiment with that name exists")
    e = Experiment(key=key, title=body.title, hypothesis=body.hypothesis, variable=body.variable, arms=arms,
                   min_per_arm=body.min_per_arm, source="owner", status="running")
    db.add(e)
    db.flush()
    e.result = lab.evaluate(db, e)
    return {"id": e.id, "key": e.key}


@router.patch("/api/lab/experiments/{eid}")
def lab_patch(eid: int, status: str, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    if status not in ("running", "concluded", "archived"):
        raise HTTPException(422, "Bad status")
    e = db.get(Experiment, eid)
    if not e:
        raise HTTPException(404, "Not found")
    e.status = status
    return {"ok": True}


@router.get("/api/posts/{item_id}/postmortem")
def post_postmortem(item_id: str, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    if not item_id.isdigit() or len(item_id) > 40:
        raise HTTPException(422, "Bad id")
    r = lab.postmortem(db, item_id)
    if not r:
        raise HTTPException(404, "Not found")
    return r
