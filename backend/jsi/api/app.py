"""FastAPI app: owner API + static PWA. Every data route requires the owner session; writes need CSRF."""
from __future__ import annotations

import asyncio
import contextlib
import os
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from .. import __version__, budget, intel, jobs, normalize_vidiq as NV, research, seed, validate
from ..config import get_settings
from ..crypto import sha256_hex
from ..db import get_db, session_scope
from ..logging_setup import log, setup_logging
from ..models import (
    AccountDaily, AccountSnapshot, AuditEvent, CommentInsight, CompetitorVideoSnapshot, Creator, JobRun,
    ProviderCall, ProviderConnection, RadarIdea, RadarRun, RawPayload, Setting,
)
from ..providers import adapters, tiktok_oauth
from ..providers.base import capability_table
from ..redact import sanitize
from ..security import Owner, login, logout, new_csrf, require_owner

setup_logging()


def _media_maintenance() -> None:
    """Startup: tidy the media volume (scratch files, superseded renders). Never deletes originals."""
    try:
        from ..db import session_scope as _ss
        from ..studio import retention
        with _ss() as db:
            r = retention.maintain(db)
        from ..logging_setup import log as _log
        _log("studio", "media maintenance", **r)
    except Exception as e:  # noqa: BLE001
        from ..logging_setup import log as _log
        _log("studio", "media maintenance failed", error=type(e).__name__)


@contextlib.asynccontextmanager
async def _lifespan(_app):
    asyncio.get_running_loop().run_in_executor(None, _media_maintenance)
    task = None
    if os.environ.get("STUDIO_SELFTEST") == "1":
        from .. import selftest
        task = asyncio.create_task(selftest.maybe_run_on_boot())
    yield
    if task and not task.done():
        task.cancel()


app = FastAPI(title="Jay Society Intelligence", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,
              lifespan=_lifespan)

CSP = ("default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
       "form-action 'self'")


@app.middleware("http")
async def headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if get_settings().public_base_url.startswith("https"):
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log("api", "unhandled", path=request.url.path, error=type(exc).__name__)
    return JSONResponse({"detail": "Server error"}, status_code=500)


def _iso(v):
    return v.isoformat() if isinstance(v, (dt.datetime, dt.date)) else v


# ------------------------------------------------------------------------------ public
@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"ok": True, "version": __version__}


class LoginIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@app.post("/api/auth/login")
def do_login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    return login(db, request, response, body.password)


@app.post("/api/auth/logout")
def do_logout(response: Response, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    logout(db, response, owner)
    return {"ok": True}


@app.get("/api/auth/session")
def session_info(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    """Confirms the session and issues a fresh CSRF token (the SPA keeps it in memory only)."""
    return {"ok": True, "csrf": new_csrf(db, owner)}


# ------------------------------------------------------------------------------ OAuth
@app.post("/api/oauth/tiktok/start")
async def tiktok_start(owner: Owner = Depends(require_owner)):
    try:
        url = await tiktok_oauth.begin(owner.session_id)
    except tiktok_oauth.OAuthError as e:
        raise HTTPException(502, str(e)) from None
    return {"url": url}


@app.get("/api/oauth/tiktok/callback")
async def tiktok_callback(request: Request, owner: Owner = Depends(require_owner)):
    q = request.query_params
    if q.get("error"):
        return RedirectResponse("/more?tiktok=denied", status_code=303)
    state, code = q.get("state", ""), q.get("code", "")
    if not state or not code or len(state) > 200 or len(code) > 2000:
        return RedirectResponse("/more?tiktok=invalid", status_code=303)
    try:
        await tiktok_oauth.complete(owner.session_id, state, code)
    except tiktok_oauth.OAuthError as e:
        log("oauth", "callback failed", reason=str(e)[:200])
        return RedirectResponse("/more?tiktok=failed", status_code=303)
    return RedirectResponse("/more?tiktok=connected", status_code=303)


@app.post("/api/oauth/tiktok/disconnect")
def tiktok_disconnect(owner: Owner = Depends(require_owner)):
    tiktok_oauth.disconnect()
    return {"ok": True}


# ------------------------------------------------------------------------------ connections & budgets
@app.get("/api/connections")
def connections(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    conns = {c.provider: {"status": c.status, "tool_count": c.tool_count, "last_ok_at": _iso(c.last_ok_at),
                          "last_error_at": _iso(c.last_error_at), "last_error": c.last_error,
                          "details": c.details} for c in db.scalars(select(ProviderConnection))}
    tok = {k: _iso(v) for k, v in tiktok_oauth.token_status().items()}
    s = get_settings()
    return {
        "tiktok": {"token": tok, "connection": conns.get("tiktok"), "redirect_uri": tiktok_oauth.redirect_uri()},
        "vidiq": {"configured": bool(s.vidiq_api_key), "connection": conns.get("vidiq"),
                  "budget": _jsonable(budget.summary(db, "vidiq"))},
        "capabilities": capability_table(),
    }


@app.post("/api/connections/vidiq/check")
async def vidiq_check(owner: Owner = Depends(require_owner)):
    try:
        async with adapters.vidiq() as p:
            res = await jobs.vq_balance(p)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"vidIQ check failed: {type(e).__name__}") from None
    return res


@app.post("/api/connections/tiktok/check")
async def tiktok_check(owner: Owner = Depends(require_owner)):
    """One free read to prove the connection: lifetime profile counters only."""
    try:
        async with adapters.tiktok() as p:
            o = await p.call("account_user_get", {"fields": ["username", "followers_count", "videos_count"]})
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"TikTok check failed: {type(e).__name__}") from None
    d = jobs.body(o) if o.result.ok else {}
    return {"status": o.result.status, "followers": d.get("followers_count"), "videos": d.get("videos_count"),
            "username": d.get("username")}


class BudgetIn(BaseModel):
    monthly_cap: int = Field(ge=0, le=150)
    daily_cap: int = Field(ge=0, le=150)
    per_call_max: int = Field(ge=0, le=20)
    enabled: bool = True


@app.put("/api/budgets/vidiq")
def set_budget(body: BudgetIn, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    b = budget.ensure_budget(db, "vidiq")
    b.monthly_cap, b.daily_cap, b.per_call_max, b.enabled = body.monthly_cap, body.daily_cap, body.per_call_max, body.enabled
    db.add(AuditEvent(actor="owner", action="budget_update", target="vidiq", details=body.model_dump()))
    return _jsonable(budget.summary(db, "vidiq"))


# ------------------------------------------------------------------------------ Today (radar)
def _latest_run(db: Session) -> RadarRun | None:
    return db.scalars(select(RadarRun).order_by(desc(RadarRun.built_at)).limit(1)).first()


def _idea(i: RadarIdea, db: Session | None = None) -> dict:
    fb = []
    if db is not None:
        from ..models import IdeaFeedback
        fb = [{"id": f.id, "kind": f.kind} for f in db.scalars(select(IdeaFeedback).where(
            IdeaFeedback.idea_id == i.id, IdeaFeedback.active.is_(True)))]
    return {"feedback": fb, "id": i.id, "rank": i.rank, "category": i.category, "kind": i.kind, "title": i.title, "action": i.action,
            "hook": i.hook, "score": i.score, "confidence": i.confidence, "components": i.components,
            "evidence": i.evidence, "hashtags": i.hashtags, "keywords": i.keywords, "sound": i.sound,
            "post_time_et": i.post_time_et, "status": i.status,
            "evidence_level": i.evidence_level, "details": i.details}


@app.get("/api/today")
def today(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    run = _latest_run(db)
    snap = db.scalars(select(AccountSnapshot).order_by(desc(AccountSnapshot.observed_at)).limit(1)).first()
    days = db.scalars(select(AccountDaily).order_by(desc(AccountDaily.date)).limit(14)).all()
    last_job = db.scalars(select(JobRun).where(JobRun.job == "daily").order_by(desc(JobRun.started_at)).limit(1)).first()
    categories = seed.categories(db)
    out: dict[str, Any] = {
        "run": None, "ideas": [], "timing": None,
        "account": None if snap is None else {
            "followers": snap.followers_count, "videos": snap.videos_count, "total_likes": snap.total_likes,
            "observed_at": _iso(snap.observed_at)},
        "last7": _sum_days(days[:7]), "prev7": _sum_days(days[7:14]),
        "last_job": None if last_job is None else {"status": last_job.status, "started_at": _iso(last_job.started_at),
                                                    "finished_at": _iso(last_job.finished_at)},
        "category_labels": {k: v.get("label", k) for k, v in categories.items()},
    }
    if run:
        out["run"] = {"id": run.id, "date_et": _iso(run.date_et), "built_at": _iso(run.built_at), "inputs": run.inputs}
        out["timing"] = run.timing
        out["ideas"] = [_idea(i, db) for i in db.scalars(select(RadarIdea).where(RadarIdea.run_id == run.id).order_by(RadarIdea.rank))]
    return out


def _sum_days(rows: list[AccountDaily]) -> dict | None:
    if not rows:
        return None
    def s(f):
        vals = [getattr(r, f) for r in rows if getattr(r, f) is not None]
        return sum(vals) if vals else None
    return {"days": len(rows), "views": s("video_views"), "likes": s("likes"), "profile_views": s("profile_views"),
            "new_followers": s("daily_new_followers"), "comments": s("comments"), "shares": s("shares")}


@app.post("/api/radar/rebuild")
async def radar_rebuild(owner: Owner = Depends(require_owner)):
    from .. import radar
    return await radar.build_async()


class IdeaPatch(BaseModel):
    status: str = Field(pattern="^(new|saved|dismissed|used)$")


@app.patch("/api/ideas/{idea_id}")
def idea_patch(idea_id: int, body: IdeaPatch, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    i = db.get(RadarIdea, idea_id)
    if not i:
        raise HTTPException(404, "Not found")
    i.status = body.status
    return _idea(i)


class FeedbackBody(BaseModel):
    kind: str = Field(pattern="^(would_record|not_my_style|wrong_audience|too_generic|already_done|save_for_later)$")
    note: str | None = Field(default=None, max_length=1000)


@app.post("/api/ideas/{idea_id}/feedback")
def idea_feedback(idea_id: int, body: FeedbackBody, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    from .. import feedback
    i = db.get(RadarIdea, idea_id)
    if not i:
        raise HTTPException(404, "Not found")
    fb = feedback.record(db, i, body.kind, body.note)
    log("feedback", "recorded", idea_id=idea_id, kind=body.kind, category=i.category)
    return {"id": fb.id, "kind": fb.kind, "idea": _idea(i, db)}


@app.delete("/api/feedback/{fid}")
def feedback_undo(fid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    from ..models import IdeaFeedback
    fb = db.get(IdeaFeedback, fid)
    if not fb:
        raise HTTPException(404, "Not found")
    fb.active = False
    if fb.idea_id and (i := db.get(RadarIdea, fb.idea_id)) is not None and i.status in ("saved", "dismissed"):
        i.status = "new"
    return {"ok": True}


@app.get("/api/feedback")
def feedback_list(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    from .. import feedback
    from ..models import IdeaFeedback
    rows = db.scalars(select(IdeaFeedback).where(IdeaFeedback.active.is_(True)).order_by(desc(IdeaFeedback.id)).limit(200)).all()
    return {"summary": feedback.summary(db), "labels": feedback.KINDS,
            "saved": [{"id": r.id, "idea_id": r.idea_id, "title": r.title, "category": r.category, "snapshot": r.snapshot,
                       "created_at": _iso(r.created_at)} for r in rows if r.kind == "save_for_later"],
            "recent": [{"id": r.id, "idea_id": r.idea_id, "kind": r.kind, "title": r.title, "category": r.category,
                        "note": r.note, "created_at": _iso(r.created_at)} for r in rows[:50]]}


@app.get("/api/influencers")
def influencer_profiles(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    from .. import influencers
    return {"profiles": _jsonable(influencers.all_profiles(db)),
            "note": "Only each creator's own posts (their profile). Clip pages about them are culture signals."}


@app.get("/api/ideas/saved")
def ideas_saved(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return [_idea(i) for i in db.scalars(select(RadarIdea).where(RadarIdea.status == "saved").order_by(desc(RadarIdea.id)).limit(50))]


# ------------------------------------------------------------------------------ analytics
@app.get("/api/analytics")
def analytics(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    snap = db.scalars(select(AccountSnapshot).order_by(desc(AccountSnapshot.observed_at)).limit(1)).first()
    days = db.scalars(select(AccountDaily).order_by(AccountDaily.date)).all()
    videos = intel.own_video_table(db)
    perf = intel.category_performance(videos)
    videos.sort(key=lambda v: v["create_time"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    return {
        "snapshot": None if snap is None else {
            "observed_at": _iso(snap.observed_at), "followers": snap.followers_count, "following": snap.following_count,
            "total_likes": snap.total_likes, "videos": snap.videos_count, "is_business_account": snap.is_business_account,
            "audience_ages": snap.audience_ages, "audience_genders": snap.audience_genders,
            "audience_countries": snap.audience_countries},
        "daily": [{"date": _iso(d.date), "views": d.video_views, "likes": d.likes, "comments": d.comments,
                   "shares": d.shares, "profile_views": d.profile_views, "followers": d.followers_count,
                   "new_followers": d.daily_new_followers, "lost_followers": d.daily_lost_followers} for d in days],
        "videos": _jsonable(videos),
        "categories": perf,
        "audience_profile": seed.get_setting(db, "audience_profile"),
    }


@app.get("/api/comments")
def comments(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    rows = db.scalars(select(CommentInsight).order_by(desc(CommentInsight.is_question), desc(CommentInsight.likes)).limit(100))
    return [{"item_id": c.item_id, "text": c.text, "likes": c.likes, "is_question": c.is_question,
             "created_at": _iso(c.created_at)} for c in rows if not c.is_owner]


# ------------------------------------------------------------------------------ research
@app.get("/api/keywords")
def keywords(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    br = intel.creator_breakouts(db)
    return _jsonable(intel.keyword_scores(db, [b["caption"] or "" for b in br])[:100])


@app.get("/api/hashtags")
def hashtags(category: str | None = None, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    cats = seed.categories(db)
    if category:
        if category not in cats:
            raise HTTPException(404, "Unknown category")
        return intel.hashtag_set(db, category, cats[category].get("seeds", []), n=8)
    latest = intel.hashtag_latest(db)
    rows = []
    for t in latest.values():
        growth = None
        if t.get("prev_view_count") and t["view_count"]:
            growth = round((t["view_count"] - t["prev_view_count"]) / t["prev_view_count"] * 100, 3)
        comp, _ = intel.competition_score(t["post_count"])
        rows.append({"tag": t["name"], "seed": t["seed"], "posts": t["post_count"], "views": t["view_count"],
                     "view_growth_pct": growth, "openness": comp, "observed_at": _iso(t["observed_at"])})
    rows.sort(key=lambda r: -(r["views"] or 0))
    return rows[:300]


@app.get("/api/sounds")
def sounds(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return _jsonable(intel.sound_climbers(db, limit=30))


@app.get("/api/timing")
def timing(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return _jsonable(intel.posting_times(db, seed.get_setting(db, "posting_slots_et") or []))


# ------------------------------------------------------------------------------ watchlist
HANDLE_RE = re.compile(r"^(?!.*\.\.)[a-z0-9_][a-z0-9._]{0,22}[a-z0-9_]$")


def _handle(h: str) -> str:
    h = h.strip().lower()
    h = re.sub(r"^https?://(www\.)?tiktok\.com/@", "", h).lstrip("@").split("/")[0].split("?")[0]
    if not HANDLE_RE.match(h):
        raise HTTPException(422, "Not a valid TikTok handle")
    return h


def _creator(c: Creator, db: Session) -> dict:
    n = db.scalar(select(func.count(func.distinct(CompetitorVideoSnapshot.video_id))).where(
        CompetitorVideoSnapshot.creator_handle == c.handle))
    return {"id": c.id, "handle": c.handle, "label": c.label, "role": c.role, "tier": c.tier,
            "categories": c.categories, "source": c.source, "verified": c.verified, "verified_at": _iso(c.verified_at),
            "followers": c.followers, "active": c.active, "notes": c.notes, "handle_status": c.handle_status,
            "handle_checked_at": _iso(c.handle_checked_at), "nickname": c.nickname, "tiktok_verified": c.tiktok_verified,
            "last_swept_at": _iso(c.last_swept_at),
            "last_collected_at": _iso(c.last_collected_at), "videos_tracked": n}


@app.get("/api/creators")
def creators(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    return {"creators": [_creator(c, db) for c in intel.watchlist(db)],
            "breakouts": _jsonable(intel.creator_breakouts(db)[:30]),
            "plan": research.credit_plan(db)}


class CreatorIn(BaseModel):
    handle: str = Field(min_length=2, max_length=120)
    label: str | None = Field(default=None, max_length=120)
    role: str = Field(default="inspiration", pattern="^(inspiration|comparable)$")
    categories: list[str] | None = None
    notes: str | None = Field(default=None, max_length=1000)


@app.post("/api/creators")
def creator_add(body: CreatorIn, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    h = _handle(body.handle)
    if db.scalar(select(Creator).where(Creator.handle == h)):
        raise HTTPException(409, "Already on the watchlist")
    c = Creator(handle=h, label=body.label, role=body.role, categories=body.categories, notes=body.notes, source="owner")
    db.add(c)
    db.flush()
    return _creator(c, db)


class CreatorPatch(BaseModel):
    label: str | None = Field(default=None, max_length=120)
    role: str | None = Field(default=None, pattern="^(inspiration|comparable)$")
    active: bool | None = None
    categories: list[str] | None = None
    notes: str | None = Field(default=None, max_length=1000)
    handle: str | None = None


@app.patch("/api/creators/{cid}")
def creator_patch(cid: int, body: CreatorPatch, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    c = db.get(Creator, cid)
    if not c:
        raise HTTPException(404, "Not found")
    data = body.model_dump(exclude_unset=True)
    if "handle" in data and data["handle"]:
        c.handle, c.verified, c.verified_at = _handle(data.pop("handle")), False, None
        c.handle_status, c.handle_checked_at = "unverified", None
    for k, v in data.items():
        setattr(c, k, v)
    return _creator(c, db)


@app.delete("/api/creators/{cid}")
def creator_delete(cid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    c = db.get(Creator, cid)
    if not c:
        raise HTTPException(404, "Not found")
    db.delete(c)
    return {"ok": True}


@app.get("/api/creators/{cid}/videos")
def creator_videos(cid: int, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    c = db.get(Creator, cid)
    if not c:
        raise HTTPException(404, "Not found")
    rows = db.scalars(select(CompetitorVideoSnapshot).where(CompetitorVideoSnapshot.creator_handle == c.handle)
                      .order_by(desc(CompetitorVideoSnapshot.observed_at)).limit(200)).all()
    seen, out = set(), []
    for r in rows:
        if r.video_id in seen:
            continue
        seen.add(r.video_id)
        out.append({"video_id": r.video_id, "views": r.views, "likes": r.likes, "comments": r.comments,
                    "shares": r.shares, "saves": r.saves, "duration_s": r.duration_s, "caption": r.caption,
                    "url": r.url, "posted_at": _iso(r.posted_at), "observed_at": _iso(r.observed_at)})
    return out


# ------------------------------------------------------------------------------ settings
EDITABLE = {"ai_engine", "audience_profile", "categories", "posting_slots_et", "feasibility", "vidiq_plan", "activity_hours_tz",
            "media_processing_enabled"}


@app.get("/api/settings")
def settings_all(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    out = {k: seed.get_setting(db, k) for k in sorted(EDITABLE)}
    out["vidiq_plan"] = {k: v for k, v in research._settings(db).items() if k in validate.PLAN_LIMITS}
    out["audience_profile"] = seed.profile(db)
    out["categories"] = {"_version": seed.CATEGORIES_VERSION, **seed.categories(db, include_disabled=True)}
    return out


@app.put("/api/settings/{key}")
def settings_put(key: str, value: Any = Body(...), owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    if key not in EDITABLE:
        raise HTTPException(404, "Unknown setting")
    if len(json.dumps(value)) > 20000:
        raise HTTPException(413, "Too large")
    if key in validate.CHECKS:
        try:
            value = validate.CHECKS[key](value)
        except validate.Invalid as e:
            raise HTTPException(422, str(e))
    if key == "media_processing_enabled" and not isinstance(value, bool):
        raise HTTPException(422, "Use true or false")
    if key == "activity_hours_tz" and value not in (None, "UTC", "America/New_York"):
        raise HTTPException(422, "Use null (automatic), \"UTC\" or \"America/New_York\"")
    if key == "posting_slots_et" and (not isinstance(value, list) or not all(isinstance(s, str) and re.match(r"^\d{2}:\d{2}$", s) for s in value)):
        raise HTTPException(422, "Use a list like [\"16:00\", \"19:00\"]")
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value
    db.add(AuditEvent(actor="owner", action="setting_update", target=key, details=None))
    return {"ok": True}


# ------------------------------------------------------------------------------ jobs & import
@app.get("/api/jobs")
def job_runs(owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    runs = db.scalars(select(JobRun).order_by(desc(JobRun.started_at)).limit(20))
    calls = db.execute(select(ProviderCall.provider, ProviderCall.status, func.count()).where(
        ProviderCall.started_at > dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1))
        .group_by(ProviderCall.provider, ProviderCall.status)).all()
    return {"runs": [{"id": r.id, "job": r.job, "trigger": r.trigger, "status": r.status, "started_at": _iso(r.started_at),
                      "finished_at": _iso(r.finished_at), "summary": r.summary} for r in runs],
            "calls_24h": [{"provider": p, "status": s, "n": n} for p, s, n in calls]}


_job_lock = asyncio.Lock()


@app.post("/api/jobs/daily")
async def job_daily(background: BackgroundTasks, owner: Owner = Depends(require_owner)):
    if _job_lock.locked():
        raise HTTPException(409, "A collection run is already in progress")

    async def run():
        async with _job_lock:
            await jobs.daily("manual")

    background.add_task(run)
    return {"started": True}


class ImportIn(BaseModel):
    kind: str = Field(pattern="^(creator_videos)$")
    handle: str
    payload: Any


@app.post("/api/import")
def import_data(body: ImportIn, owner: Owner = Depends(require_owner), db: Session = Depends(get_db)):
    """Manual import, e.g. a vidIQ result copied from a Claude chat. Stored as source=import."""
    raw = json.dumps(body.payload)[:2_000_000]
    if len(raw) >= 2_000_000:
        raise HTTPException(413, "Too large")
    h = _handle(body.handle)
    vids = NV.creator_videos(body.payload)
    if not vids:
        raise HTTPException(422, "No videos recognized in that payload")
    t = dt.datetime.now(dt.timezone.utc)
    clean = sanitize(body.payload, get_settings().secret_values)
    db.add(RawPayload(provider="vidiq", tool="import:creator_videos", sha256=sha256_hex(raw), payload=clean,
                      expires_at=t + dt.timedelta(days=get_settings().raw_retention_days), source="import"))
    for v in vids:
        db.add(CompetitorVideoSnapshot(creator_handle=h, observed_at=t, provider="import", **v))
    c = db.scalar(select(Creator).where(Creator.handle == h))
    if c is None:
        db.add(Creator(handle=h, source="import"))
    db.add(AuditEvent(actor="owner", action="import", target=h, details={"videos": len(vids)}))
    return {"imported": len(vids)}


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    return _iso(o)


# ------------------------------------------------------------------------------ static PWA
from .extra import router as extra_router  # noqa: E402  (registered before the SPA catch-all)

app.include_router(extra_router)


def _static_dir() -> Path | None:
    s = get_settings().static_dir
    p = Path(s) if s else Path(__file__).resolve().parents[3] / "web" / "out"
    return p if p.is_dir() else None


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    root = _static_dir()
    if root is None:
        return JSONResponse({"detail": "frontend not built"}, status_code=404)
    root = root.resolve()
    for cand in (root / path, root / f"{path}.html", root / path / "index.html"):
        try:
            c = cand.resolve()
        except OSError:
            continue
        if c.is_file() and root in c.parents or c == root / "index.html":
            if c.is_file():
                resp = FileResponse(c)
                if c.name in ("sw.js", "manifest.webmanifest") or c.suffix == ".html":
                    resp.headers["Cache-Control"] = "no-cache"
                return resp
    return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
