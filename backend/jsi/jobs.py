"""Scheduled jobs. Run as `python -m jsi.jobs daily|cleanup|radar`.

The daily collector is idempotent: snapshots are deduplicated (unchanged metrics extend
`confirmed_until` instead of inserting), and a Postgres advisory lock prevents overlapping runs.
Each step is isolated: one failing step marks the run `partial`, never aborts the others.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import re
import sys
import traceback
from typing import Any, Awaitable, Callable

from sqlalchemy import delete, func, select, text

from . import budget, normalize as N, normalize_vidiq as NV, seed
from .config import get_settings
from .db import session_scope
from .logging_setup import log, setup_logging
from .models import (
    AccountDaily, AccountSnapshot, CategoryBenchmark, CommentInsight, CompetitorVideoSnapshot, Creator, JobRun,
    OAuthState, OwnVideo, OwnVideoSnapshot, PostSettingSnapshot, ProviderCall, RawPayload, SearchSnapshot,
    HashtagSnapshot, SoundExample, SoundSnapshot,
)
from .providers import adapters
from .providers.mcp_client import McpProvider, ToolRefused
from .providers.tiktok_oauth import token_status

UTC = dt.timezone.utc
LOCK_DAILY = 7331002

ACCOUNT_FIELDS = [
    "username", "display_name", "followers_count", "following_count", "total_likes", "videos_count",
    "is_business_account", "has_advanced_access", "video_views", "unique_video_views", "profile_views", "likes",
    "comments", "shares", "daily_new_followers", "daily_lost_followers", "daily_total_followers", "engaged_audience",
    "bio_link_clicks", "audience_activity", "audience_ages", "audience_genders", "audience_countries",
]


def now() -> dt.datetime:
    return dt.datetime.now(UTC)


def body(outcome) -> Any:
    d = outcome.result.data
    return d.get("data", d) if isinstance(d, dict) else d


class Run:
    def __init__(self, job: str, trigger: str):
        self.job, self.trigger = job, trigger
        self.summary: dict[str, Any] = {"steps": {}}
        self.failed = 0
        with session_scope() as db:
            r = JobRun(job=job, trigger=trigger, status="running")
            db.add(r)
            db.flush()
            self.id = r.id

    async def step(self, name: str, fn: Callable[[], Awaitable[Any]]) -> Any:
        try:
            res = await fn()
            self.summary["steps"][name] = {"ok": True, **(res if isinstance(res, dict) else {"result": res})}
            return res
        except ToolRefused as e:
            self.summary["steps"][name] = {"ok": False, "refused": str(e)[:300]}
        except Exception as e:  # noqa: BLE001
            self.failed += 1
            self.summary["steps"][name] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}
            log("jobs", "step failed", step=name, error=type(e).__name__, tb=traceback.format_exc()[-800:])
        return None

    def finish(self, status: str | None = None) -> dict:
        st = status or ("ok" if self.failed == 0 else "partial")
        with session_scope() as db:
            r = db.get(JobRun, self.id)
            r.status, r.finished_at, r.summary = st, now(), self.summary
        log("jobs", "finished", job=self.job, status=st, run_id=self.id, steps=_compact(self.summary["steps"]))
        return {"run_id": self.id, "status": st, **self.summary}


def _compact(steps: dict) -> dict:
    """Short, non-sensitive step outcomes for the log: counts, statuses and error texts only."""
    out: dict[str, Any] = {}
    for name, r in steps.items():
        c: dict[str, Any] = {"ok": r.get("ok")}
        for k, v in r.items():
            if k in ("error", "refused", "skipped", "note", "reason"):
                c[k] = str(v)[:160]
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                c[k] = v
        if isinstance(r.get("done"), list):
            c["tasks"] = [{k: t.get(k) for k in ("task", "status", "posts", "new", "reason") if t.get(k) is not None}
                          for t in r["done"]][:12]
        if isinstance(r.get("plan"), dict):
            c["plan"] = {k: v for k, v in r["plan"].items() if isinstance(v, (int, float))}
        out[name] = c
    return out


async def in_sessions(run: "Run", opener, steps: list, retries: int = 1) -> None:
    """Run each step in its own MCP session. A dropped connection cancels the MCP client's task
    group (CancelledError, a BaseException); that must fail only the step, never the whole job.
    A lost step is retried in a fresh session (steps skip work already stored, so this resumes)."""
    for name, fn in steps:
        for attempt in range(retries + 1):
            try:
                async with opener(run.id) as p:
                    await run.step(name, lambda: fn(p))
                break
            except (KeyboardInterrupt, SystemExit):
                raise
            except BaseException as e:  # noqa: BLE001
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    task.uncancel()
                if attempt < retries:
                    log("jobs", "session lost, retrying", step=name, error=type(e).__name__)
                    await asyncio.sleep(3)
                    continue
                run.failed += 1
                run.summary["steps"][name] = {"ok": False, "error": f"session lost: {type(e).__name__}: {str(e)[:200]}"}
                log("jobs", "step failed", step=name, error=f"session lost: {type(e).__name__}")


def _done_recently(model, kind_field: str | None, kind, seed_field: str = "seed", hours: int = 1) -> set:
    """Seeds already stored in the last hour, so a retried step resumes instead of duplicating rows."""
    since = now() - dt.timedelta(hours=hours)
    with session_scope() as db:
        q = select(getattr(model, seed_field)).where(model.observed_at >= since)
        if kind_field:
            q = q.where(getattr(model, kind_field) == kind)
        return set(db.scalars(q))


# ------------------------------------------------------------------------------- TikTok steps
async def tt_account(p: McpProvider) -> dict:
    today = dt.date.today()
    with session_scope() as db:
        have = db.scalar(select(func.count()).select_from(AccountDaily))
    start = today - dt.timedelta(days=59 if not have else 10)  # first run backfills the 60-day maximum
    o = await p.call("account_user_get", {"fields": ACCOUNT_FIELDS, "start_date": start.isoformat(),
                                          "end_date": (today - dt.timedelta(days=1)).isoformat()})
    if not o.result.ok:
        raise RuntimeError(f"account_user_get {o.result.status}: {o.result.reason}")
    snap, days = N.account(body(o))
    t = now()
    with session_scope() as db:
        db.add(AccountSnapshot(observed_at=t, source_call_id=o.call_id, **snap))
        written = 0
        for d in days:
            row = db.get(AccountDaily, d["date"])
            if row is None:
                db.add(AccountDaily(first_observed_at=t, last_observed_at=t, source_call_id=o.call_id, **d))
            else:
                existing = {f: getattr(row, f) for f in (*N.ACCOUNT_DAILY_FIELDS, "audience_activity")}
                merged, overrides = N.merge_daily(existing, d)
                for k, v in merged.items():
                    setattr(row, k, v)
                row.last_observed_at, row.source_call_id = t, o.call_id
                if overrides:
                    row.stale_overrides = {**(row.stale_overrides or {}), **overrides}
            written += 1
    return {"days": written, "from": start.isoformat(), "followers": snap.get("followers_count")}


async def tt_posts(p: McpProvider, max_pages: int = 30) -> dict:
    cursor, pages, seen = None, 0, []
    t = now()
    new_snaps = extended = 0
    while pages < max_pages:
        args: dict[str, Any] = {"fields": N.POST_FIELDS, "max_count": 20}
        if cursor:
            args["cursor"] = cursor
        o = await p.call("account_user_post_list_get", args)
        if not o.result.ok:
            raise RuntimeError(f"post_list {o.result.status}: {o.result.reason}")
        vids, cursor, more = N.post_page(body(o) or {})
        pages += 1
        with session_scope() as db:
            for raw in vids:
                parsed = N.post(raw, t)
                if not parsed:
                    continue
                video, snap = parsed
                seen.append(video["item_id"])
                row = db.get(OwnVideo, video["item_id"])
                if row is None:
                    db.add(OwnVideo(first_seen_at=t, last_seen_at=t, **video))
                    db.flush()
                else:
                    for k, v in video.items():
                        if v is not None:
                            setattr(row, k, v)
                    row.last_seen_at, row.missing_since = t, None
                last = db.scalars(select(OwnVideoSnapshot).where(OwnVideoSnapshot.item_id == video["item_id"])
                                  .order_by(OwnVideoSnapshot.observed_at.desc()).limit(1)).first()
                if last is not None and last.metrics_hash == snap["metrics_hash"]:
                    last.confirmed_until = t
                    extended += 1
                    continue
                db.add(OwnVideoSnapshot(item_id=video["item_id"], observed_at=t, confirmed_until=t,
                                        source_call_id=o.call_id, **snap))
                new_snaps += 1
        if not more or not cursor:
            break
    with session_scope() as db:
        if seen:
            for row in db.scalars(select(OwnVideo).where(OwnVideo.item_id.not_in(seen), OwnVideo.missing_since.is_(None))):
                row.missing_since = t
    return {"videos": len(seen), "pages": pages, "new_snapshots": new_snaps, "unchanged": extended}


async def tt_searches(p: McpProvider, categories: dict) -> dict:
    t = now()
    n = 0
    done_lists = _done_recently(SearchSnapshot, None, None, seed_field="kind")
    done_seeds = _done_recently(SearchSnapshot, "kind", "related")
    for kind, args in (("general", {"is_personalized": False}), ("personalized", {"is_personalized": True})):
        if kind in done_lists:
            continue
        o = await p.call("discovery_search", args)
        if o.result.ok:
            with session_scope() as db:
                db.add(SearchSnapshot(observed_at=t, kind=kind, seed=None, keywords=N.keywords(body(o) or {}),
                                      source_call_id=o.call_id))
            n += 1
    seeds = sorted({s for c in categories.values() for s in c.get("seeds", [])})
    for s in seeds:
        if s in done_seeds:
            continue
        o = await p.call("discovery_search_recommend_get", {"query": s})
        if o.result.ok:
            with session_scope() as db:
                db.add(SearchSnapshot(observed_at=t, kind="related", seed=s, keywords=N.keywords(body(o) or {}),
                                      source_call_id=o.call_id))
            n += 1
    return {"snapshots": n, "seeds": len(seeds)}


async def tt_hashtags(p: McpProvider, categories: dict) -> dict:
    t = now()
    rows = 0
    seeds = sorted({s for c in categories.values() for s in c.get("seeds", [])} | {"jaysociety", "streamerclips"})
    done = _done_recently(HashtagSnapshot, None, None)
    for s in seeds:
        if s in done:
            continue
        kw = re.sub(r"[^0-9A-Za-z_]", "", s)  # TikTok rejects keywords with spaces
        if not kw:
            continue
        o = await p.call("account_user_hashtag_suggestion_get", {"keyword": kw, "language": "en"})
        if not o.result.ok:
            continue
        with session_scope() as db:
            for h in N.hashtags(body(o) or {}):
                db.add(HashtagSnapshot(observed_at=t, seed=s, source_call_id=o.call_id, **h))
                rows += 1
    return {"seeds": len(seeds), "rows": rows}


async def tt_sounds(p: McpProvider) -> dict:
    t = now()
    rows = 0
    tracks: list[dict] = []
    for rng in ("1DAY", "7DAY"):
        o = await p.call("discovery_cml_list_get", {"country_code": "US", "date_range": rng})
        if not o.result.ok:
            continue
        parsed = N.cml(body(o) or {})
        with session_scope() as db:
            for tr in parsed:
                db.add(SoundSnapshot(observed_at=t, country="US", date_range=rng, source_call_id=o.call_id, **tr))
                rows += 1
        if rng == "7DAY":
            tracks = parsed
    # example videos for the fastest climbers (some tracks legitimately have none: code 40002)
    climbers = sorted(tracks, key=lambda tr: -(N.cml_momentum(tr["rank_history"]) or -999))[:8]
    examples = 0
    for tr in climbers:
        o = await p.call("discovery_cml_post_list_get", {"commercial_music_id": tr["commercial_music_id"],
                                                         "country_code": "US"})
        if not o.result.ok:
            continue
        with session_scope() as db:
            for ex in N.cml_examples(body(o) or {}):
                exists = db.scalar(select(SoundExample.id).where(
                    SoundExample.commercial_music_id == tr["commercial_music_id"], SoundExample.video_id == ex["video_id"]))
                if not exists:
                    db.add(SoundExample(commercial_music_id=tr["commercial_music_id"], observed_at=t, **ex))
                    examples += 1
    return {"chart_rows": rows, "examples": examples}


async def tt_comments(p: McpProvider, limit_videos: int = 6) -> dict:
    t = now()
    with session_scope() as db:
        sub = (select(OwnVideoSnapshot.item_id, func.max(OwnVideoSnapshot.comments).label("c"))
               .group_by(OwnVideoSnapshot.item_id).subquery())
        ids = [r[0] for r in db.execute(select(sub.c.item_id).where(sub.c.c > 0).order_by(sub.c.c.desc()).limit(limit_videos))]
    added = 0
    for vid in ids:
        o = await p.call("account_user_comment_list_get", {"video_id": vid, "max_count": 30, "status": "PUBLIC",
                                                           "sort_field": "likes", "sort_order": "desc"})
        if not o.result.ok:
            continue
        with session_scope() as db:
            for c in N.comments(body(o) or {}):
                if db.scalar(select(CommentInsight.id).where(CommentInsight.item_id == vid,
                                                             CommentInsight.comment_key == c["comment_key"])):
                    continue
                db.add(CommentInsight(item_id=vid, observed_at=t, **c))
                added += 1
    return {"videos": len(ids), "new_comments": added}


async def tt_weekly(p: McpProvider) -> dict:
    t = now()
    with session_scope() as db:
        last = db.scalar(select(func.max(CategoryBenchmark.observed_at)))
    if last and t - last < dt.timedelta(days=7):
        return {"skipped": "fresh"}
    for cat in ("MEDIA_AND_ENTERTAINMENT", "GAMING"):
        o = await p.call("account_user_benchmark_get", {"business_category": cat})
        if o.result.ok and isinstance(body(o), dict):
            with session_scope() as db:
                db.add(CategoryBenchmark(observed_at=t, business_category=cat, metrics=body(o), source_call_id=o.call_id))
    o = await p.call("account_user_post_setting_get", {})
    if o.result.ok and isinstance(body(o), dict):
        with session_scope() as db:
            db.add(PostSettingSnapshot(observed_at=t, settings=body(o)))
    return {"benchmarks": 2}


# ------------------------------------------------------------------------------- vidIQ steps
def _find_balance(d: Any) -> dict | None:
    if isinstance(d, dict):
        if "totalCredits" in d:
            return d
        for v in d.values():
            r = _find_balance(v)
            if r:
                return r
    if isinstance(d, str):
        import json
        try:
            return _find_balance(json.loads(d))
        except ValueError:
            return None
    return None


async def vq_balance(p: McpProvider) -> dict:
    o = await p.call("vidiq_balance", {})
    bal = _find_balance(o.result.data) or _find_balance(o.result.text)
    if not bal:
        raise RuntimeError(f"balance unreadable ({o.result.status})")
    with session_scope() as db:
        budget.record_balance(db, "vidiq", bal)
    return {"total": bal.get("totalCredits"), "resets": bal.get("renewableResetsAt")}


async def vq_watchlist(p: McpProvider, per_day: int) -> dict:
    """On-demand only now (see jsi.research for the automatic credit plan). Rotates through active creators, oldest-collected first. 5 credits each; the budget guard
    refuses anything over the daily/monthly caps, which ends the step cleanly."""
    with session_scope() as db:
        creators = list(db.scalars(select(Creator).where(Creator.active.is_(True))
                                   .order_by(Creator.last_collected_at.asc().nulls_first()).limit(per_day)))
        handles = [(c.id, c.handle) for c in creators]
    done = []
    for cid, handle in handles:
        try:
            o = await p.call("vidiq_tiktok_profile_videos", {"handle": handle})
        except ToolRefused as e:
            return {"collected": done, "stopped": str(e)[:200]}
        t = now()
        vids = NV.creator_videos(o.result.data) if o.result.ok else []
        with session_scope() as db:
            c = db.get(Creator, cid)
            c.last_collected_at = t
            if o.result.ok and vids:
                c.verified, c.verified_at = True, t
            elif o.result.status == "provider_error":
                c.notes = ((c.notes or "") + f"\n{t:%Y-%m-%d}: provider could not resolve @{handle}").strip()[-1000:]
            for v in vids:
                db.add(CompetitorVideoSnapshot(creator_handle=handle, observed_at=t, source_call_id=o.call_id,
                                               provider="vidiq", **v))
        done.append({"handle": handle, "status": o.result.status, "videos": len(vids)})
    return {"collected": done}


# ------------------------------------------------------------------------------- orchestration
def _try_lock(db, key: int) -> bool:
    return bool(db.execute(text("select pg_try_advisory_lock(:k)"), {"k": key}).scalar())


async def daily(trigger: str = "cron") -> dict:
    s = get_settings()
    from .db import engine
    conn = engine().connect()
    try:
        if not conn.execute(text("select pg_try_advisory_lock(:k)"), {"k": LOCK_DAILY}).scalar():
            log("jobs", "daily already running; skipped")
            return {"status": "skipped", "reason": "already running"}
        with session_scope() as db:
            seed.run(db)
            categories = seed.categories(db)
        run = Run("daily", trigger)
        tt = token_status()
        if tt.get("connected") and tt.get("status") != "needs_reconnect":
            await in_sessions(run, adapters.tiktok, [
                ("tiktok_account", tt_account),
                ("tiktok_posts", tt_posts),
                ("tiktok_searches", lambda p: tt_searches(p, categories)),
                ("tiktok_hashtags", lambda p: tt_hashtags(p, categories)),
                ("tiktok_sounds", tt_sounds),
                ("tiktok_comments", tt_comments),
                ("tiktok_weekly", tt_weekly),
            ])
        else:
            run.summary["steps"]["tiktok"] = {"ok": False, "skipped": "TikTok not connected"}
        if s.vidiq_api_key:
            from . import research
            await in_sessions(run, adapters.vidiq, [
                ("vidiq_balance", vq_balance),
                ("vidiq_research", research.run_daily),
            ])
        else:
            run.summary["steps"]["vidiq"] = {"ok": False, "skipped": "VIDIQ_API_KEY not set"}
        try:
            from . import radar
            await run.step("radar", lambda: radar.build_async())
        except ImportError:
            pass

        async def _studio_and_lab() -> dict:
            from . import lab
            from .studio import packages as P
            with session_scope() as db:
                due = P.dispatch_due(db)
                matched = P.reconcile_published(db)
                exps = lab.run_all(db)
            return {"dispatched": len(due), "confirmed_published": len(matched), "experiments": exps}

        async def _audit() -> dict:
            from . import audit, radar
            with session_scope() as db:
                cur = audit.latest(db, version=radar.VERSION)
                base = audit.latest(db, exclude_version=radar.VERSION)
                out = {}
                for label, r in (("baseline", base), ("current", cur)):
                    if r is None:
                        continue
                    a = audit.run_audit(db, r)
                    log("radar_audit", f"{label} run", run_id=a["run_id"], version=a["version"], inputs=a["inputs"])
                    for idea in a["ideas"]:
                        log("radar_audit", f"{label} idea", run_id=a["run_id"], **idea)
                    out[label] = a["run_id"]
            return out

        await run.step("radar_audit", _audit)

        async def _research_audit() -> dict:
            from . import research_audit
            with session_scope() as db:
                return research_audit.run(db)

        await run.step("research_audit", _research_audit)
        await run.step("studio_lab", _studio_and_lab)

        async def _ai_readings() -> dict:
            from . import ai, ai_tasks
            with session_scope() as db:
                on, why = ai.available(db)
            if not on:
                return {"skipped": why}
            out = await ai_tasks.run_daily(session_scope)
            with session_scope() as db:
                sp = ai.spend(db)
            return {k: (v if isinstance(v, dict) else {}) for k, v in out.items()} | {
                "usd_today": sp["today"]["usd"], "usd_month": sp["month"]["usd"]}

        await run.step("ai_readings", _ai_readings)

        async def _health() -> dict:
            from . import health
            with session_scope() as db:
                rep = health.report(db)
            log("health", "data report", **{k: rep[k] for k in ("counts", "ranges", "null_rates", "account",
                                                                 "activity_timezone", "checks", "ok")})
            return {"ok_all": rep["ok"], "failed_checks": [c["check"] for c in rep["checks"] if not c["ok"]]}

        await run.step("data_health", _health)
        return run.finish()
    finally:
        try:
            conn.execute(text("select pg_advisory_unlock(:k)"), {"k": LOCK_DAILY})
        finally:
            conn.close()


async def cleanup(trigger: str = "cron") -> dict:
    run = Run("cleanup", trigger)
    t = now()

    async def go() -> dict:
        with session_scope() as db:
            raw = db.execute(delete(RawPayload).where(RawPayload.expires_at < t)).rowcount
            st = db.execute(delete(OAuthState).where(OAuthState.expires_at < t - dt.timedelta(days=1))).rowcount
            calls = db.execute(delete(ProviderCall).where(ProviderCall.started_at < t - dt.timedelta(days=400))).rowcount
        # media retention runs in jsi-app, the only service that has the media volume (studio/retention.py)
        return {"raw_payloads": raw, "oauth_states": st, "old_calls": calls}

    await run.step("retention", go)
    return run.finish()


def main(argv: list[str]) -> int:
    setup_logging()
    cmd = argv[1] if len(argv) > 1 else "daily"
    if cmd == "daily":
        res = asyncio.run(daily("cron"))
        asyncio.run(cleanup("cron"))
    elif cmd == "cleanup":
        res = asyncio.run(cleanup("manual"))
    elif cmd == "health":
        from . import health
        with session_scope() as db:
            res = health.report(db)
        log("health", "data report", **res)
        res = {"status": "ok"}
    elif cmd == "radar":
        from . import radar
        res = asyncio.run(radar.build_async())
    else:
        print(f"unknown job {cmd}", file=sys.stderr)
        return 2
    return 0 if res.get("status") in ("ok", "partial", "skipped", None) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
