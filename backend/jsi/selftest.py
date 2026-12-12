"""Production Studio self-test with real footage (enabled by STUDIO_SELFTEST=1 on jsi-app).

It drives the same HTTP endpoints the phone UI calls, in-process, with a short-lived session that is revoked at the
end and audited as "selftest":
  upload -> analyze (clip finder) -> render 1080x1920 -> Humanizer -> pre-post check -> request approval -> review
  -> approve exactly that hash -> schedule -> scheduled time passes -> "Time to post" -> archive.
Nothing is ever sent to TikTok (posting is manual only; there is no provider publishing in the code).

Footage: a public-domain or CC0 video with sound found on Wikimedia Commons at run time (licence checked from the
file's metadata; source URL logged). Persistence: each run records its stored files; the next boot checks that
they are still on the volume, which proves uploads survive redeploys.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import secrets
import time

import httpx
from sqlalchemy import select

from .config import get_settings
from .crypto import sha256_hex
from .db import session_scope
from .logging_setup import log
from .models import AuditEvent, MediaAsset, OwnerSession
from .studio import media, storage

UTC = dt.timezone.utc
STATE_KEY = "_studio_selftest"
COMMONS = "https://commons.wikimedia.org/w/api.php"
UA = "JSI-studio-selftest/1.0 (automated media pipeline check)"
QUERIES = ["filetype:video interview", "filetype:video speech", "filetype:video talk show", "filetype:video lecture"]
MAX_BYTES = 40 * 1024 * 1024


def _free_license(meta: dict) -> str | None:
    lic = ((meta.get("LicenseShortName") or {}).get("value") or "").strip()
    low = lic.lower()
    if "cc0" in low or low.startswith("public domain") or low in ("pd", "pd-usgov", "pd-us"):
        return lic
    return None


async def find_clip(client: httpx.AsyncClient) -> list[dict]:
    """Candidate WebM files with a free licence, 1-40 MB."""
    out = []
    for q in QUERIES:
        r = await client.get(COMMONS, params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrlimit": 25,
            "gsrsearch": q, "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata"}, headers={"User-Agent": UA})
        r.raise_for_status()
        for page in (r.json().get("query") or {}).get("pages", {}).values():
            ii = (page.get("imageinfo") or [{}])[0]
            lic = _free_license(ii.get("extmetadata") or {})
            if ii.get("mime") == "video/webm" and lic and 1_000_000 <= (ii.get("size") or 0) <= MAX_BYTES:
                out.append({"title": page["title"], "url": ii["url"], "page": ii.get("descriptionurl"),
                            "license": lic, "size": ii["size"]})
    return out


async def _download(client: httpx.AsyncClient, url: str) -> bytes:
    async with client.stream("GET", url, headers={"User-Agent": UA}) as r:
        r.raise_for_status()
        buf = bytearray()
        async for chunk in r.aiter_bytes():
            buf += chunk
            if len(buf) > MAX_BYTES:
                raise ValueError("too large")
        return bytes(buf)


def _check_previous() -> dict | None:
    """Files stored by the previous self-test must still be on the volume (persistence across redeploys)."""
    from . import seed
    with session_scope() as db:
        prev = seed.get_setting(db, STATE_KEY)
        if not prev or not prev.get("files"):
            return None
        found = []
        for f in prev["files"]:
            a = db.get(MediaAsset, f["asset_id"])
            ok = bool(a) and storage.path_for(f["key"]).exists()
            found.append({**f, "still_there": ok, "status": a.status if a else "row missing"})
        return {"previous_run_at": prev.get("at"), "files": found, "all_kept": all(x["still_there"] for x in found)}


def _archive_leftovers() -> None:
    """A test package from an interrupted run is archived (its original stays stored, like every original)."""
    from .models import ContentPackage
    from .studio import packages as P
    with session_scope() as db:
        for p in db.scalars(select(ContentPackage).where(ContentPackage.title.like("SELF-TEST%"),
                                                         ContentPackage.state != "archived")):
            try:
                P.move(p, "archived", "system", "self-test leftover")
            except P.TransitionError:
                p.state = "archived"


def _session() -> tuple[str, str, object]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    with session_scope() as db:
        s = OwnerSession(token_hash=sha256_hex(token), csrf_hash=sha256_hex(csrf),
                         expires_at=dt.datetime.now(UTC) + dt.timedelta(minutes=30), last_seen_at=dt.datetime.now(UTC))
        db.add(s)
        db.add(AuditEvent(actor="selftest", action="selftest_start", target=None, details=None))
        db.flush()
        return token, csrf, s.id


def _revoke(sid) -> None:
    with session_scope() as db:
        s = db.get(OwnerSession, sid)
        if s:
            s.revoked_at = dt.datetime.now(UTC)
        db.add(AuditEvent(actor="selftest", action="selftest_end", target=None, details=None))


async def run() -> dict:
    from . import seed
    from .api.app import app
    t0 = time.monotonic()
    steps: dict[str, dict] = {}
    report = {"at": dt.datetime.now(UTC).isoformat(), "steps": steps, "persistence": _check_previous()}
    s = get_settings()
    report["storage"] = {"persistent": s.storage_persistent, "dir_is_volume": bool(s.storage_dir.startswith("/data"))}

    def step(name, ok, **kw):
        steps[name] = {"ok": bool(ok), **kw}
        log("selftest", name, ok=bool(ok), **kw)
        return ok

    if not media.available():
        step("ffmpeg", False, error="ffmpeg missing")
        return report
    _archive_leftovers()
    token, csrf, sid = _session()
    with session_scope() as db:
        was_on = bool(seed.get_setting(db, "media_processing_enabled"))
        seed.set_setting(db, "media_processing_enabled", True)
    pid = None
    try:
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as web:
            cands = await find_clip(web)
            step("find_footage", cands, candidates=len(cands))
            data, clip = None, None
            for c in cands[:6]:
                try:
                    data = await _download(web, c["url"])
                except (httpx.HTTPError, ValueError):
                    continue
                path = storage.tmp_dir() / f"selftest-{secrets.token_hex(4)}.webm"
                path.write_bytes(data)
                try:
                    info = await asyncio.to_thread(media.probe, path)
                finally:
                    path.unlink(missing_ok=True)
                if info["has_audio"] and 15 <= info["duration"] <= 600:
                    clip = c | {"duration": round(info["duration"], 1), "resolution": f"{info['width']}x{info['height']}"}
                    break
            if not step("download_footage", clip, **({k: clip[k] for k in ("title", "page", "license", "duration", "resolution")} if clip else {})):
                return report
            report["footage"] = clip

        transport = httpx.ASGITransport(app=app)
        base = s.public_base_url or "https://jsi.local"
        async with httpx.AsyncClient(transport=transport, base_url=base, timeout=600) as api:
            from .security import COOKIE, CSRF_HEADER
            api.cookies.set(COOKIE, token)
            api.headers[CSRF_HEADER] = csrf
            r = await api.put("/api/studio/uploads", params={"filename": "SELF-TEST not for posting.webm", "category": "talking"},
                              content=data, headers={"content-type": "video/webm"})
            if not step("upload", r.status_code == 200, status=r.status_code, bytes=len(data)):
                return report
            up = r.json()
            pid, aid = up["package_id"], up["asset"]["id"]
            report["files"] = [{"asset_id": aid, "kind": "upload"}]
            await api.patch(f"/api/studio/packages/{pid}", json={"title": "SELF-TEST · not for posting"})

            r = await api.post(f"/api/studio/assets/{aid}/analyze")
            a = (await api.get(f"/api/studio/assets/{aid}")).json()
            clips = a.get("clips") or []
            if not step("analyze", r.status_code == 200 and clips, status=r.status_code, clips=len(clips),
                        best_score=clips[0]["score"] if clips else None,
                        lufs=(a.get("analysis") or {}).get("integrated_lufs_est"),
                        advice=[x["key"] for x in (a.get("analysis") or {}).get("advice") or []]):
                return report

            enh = [x["key"] for x in a["analysis"].get("advice") or [] if x["key"] in ("loudnorm", "sharpen", "color", "denoise")]
            r = await api.post(f"/api/studio/packages/{pid}/render", json={"clip_id": clips[0]["id"], "enhance": enh, "frame": "fill"})
            p = (await api.get(f"/api/studio/packages/{pid}")).json()
            rnd = p.get("render") or {}
            pr = rnd.get("probe") or {}
            if not step("render", r.status_code == 200 and pr.get("width") == 1080 and pr.get("height") == 1920,
                        status=r.status_code, size=f"{pr.get('width')}x{pr.get('height')}",
                        duration=pr.get("duration"), enhance=enh):
                return report
            f = await api.get(rnd["file_url"])
            step("serve_file", f.status_code == 200 and len(f.content) == rnd["size_bytes"], status=f.status_code)

            h = (await api.post(f"/api/studio/packages/{pid}/humanize", json={"mode": "rules", "text": p["caption"] or "test"})).json()
            step("humanizer", "text" in h, changes=len(h.get("changes") or []))

            when = dt.datetime.now(UTC) + dt.timedelta(seconds=75)
            r = await api.patch(f"/api/studio/packages/{pid}", json={"caption": h.get("text") or "self-test",
                                                                      "scheduled_for": when.isoformat()})
            step("edit_package", r.status_code == 200, status=r.status_code)

            r = await api.post(f"/api/studio/packages/{pid}/precheck")
            pc = r.json()
            step("precheck", r.status_code == 200 and pc.get("checks"), checks=len(pc.get("checks") or []),
                 failed=[c["check"] for c in pc.get("checks") or [] if not c["ok"]],
                 ai=(pc.get("ai") or {}).get("verdict") or pc.get("ai_error"))

            r1 = await api.post(f"/api/studio/packages/{pid}/request-approval")
            rv = (await api.get(f"/api/studio/packages/{pid}/review")).json()
            bad = await api.post(f"/api/studio/packages/{pid}/approve", json={"package_hash": "0" * 64})
            r2 = await api.post(f"/api/studio/packages/{pid}/approve", json={"package_hash": rv["package_hash"]})
            step("approval_gate", r1.status_code == 200 and bad.status_code >= 400 and r2.status_code == 200,
                 wrong_hash_refused=bad.status_code >= 400, exact_hash_approved=r2.status_code == 200)

            r = await api.post(f"/api/studio/packages/{pid}/queue")
            step("schedule", r.status_code == 200, status=r.status_code, scheduled_for=when.isoformat())
            await asyncio.sleep(max(0.0, (when - dt.datetime.now(UTC)).total_seconds()) + 3)
            p = (await api.get(f"/api/studio/packages/{pid}")).json()
            step("time_to_post", p["state"] == "needs_manual_finish", state=p["state"],
                 note="manual posting only; nothing is sent to TikTok")

            r = await api.post(f"/api/studio/packages/{pid}/archive")
            step("archive", r.status_code == 200, status=r.status_code)
            report["files"].append({"asset_id": rnd["id"], "kind": "render"})
    except Exception as e:  # noqa: BLE001
        step("error", False, error=type(e).__name__, detail=str(e)[:200])
    finally:
        _revoke(sid)
        with session_scope() as db:
            seed.set_setting(db, "media_processing_enabled", was_on)
            files = []
            for f in report.get("files") or []:
                a = db.get(MediaAsset, f["asset_id"])
                if a:
                    files.append({**f, "key": a.storage_key, "bytes": a.size_bytes})
            report["files"] = files
            report["package_id"] = pid
            report["ok"] = all(v["ok"] for v in steps.values())
            report["seconds"] = round(time.monotonic() - t0, 1)
            seed.set_setting(db, STATE_KEY, report)
        log("selftest", "done", ok=report["ok"], seconds=report["seconds"],
            persistence=(report["persistence"] or {}).get("all_kept"))
    return report


MAX_RUNS = 3


async def maybe_run_on_boot(delay_s: float = 20) -> None:
    """Runs once per Railway deployment while STUDIO_SELFTEST=1 (the app sleeps and wakes, which reboots it; that
    must not create a new test upload each time), at most MAX_RUNS times in total."""
    import os

    from . import seed
    dep = os.environ.get("RAILWAY_DEPLOYMENT_ID") or "local"
    with session_scope() as db:
        prev = seed.get_setting(db, STATE_KEY) or {}
        runs = int(prev.get("runs") or 0)
    if prev.get("deployment") == dep or runs >= MAX_RUNS:
        p = _check_previous()
        log("selftest", "persistence check", all_kept=(p or {}).get("all_kept"), runs=runs, skipped="already ran")
        return
    await asyncio.sleep(delay_s)
    rep = await run()
    with session_scope() as db:
        seed.set_setting(db, STATE_KEY, {**rep, "deployment": dep, "runs": runs + 1})


def latest() -> dict | None:
    from . import seed
    with session_scope() as db:
        return seed.get_setting(db, STATE_KEY)


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(run())
