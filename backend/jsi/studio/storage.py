"""Private media storage on the local filesystem (a Railway volume in production). Keys are random;
paths are never derived from user input, and files are only ever served to the signed-in owner."""
from __future__ import annotations

import hashlib
import os
import secrets
import shutil
from pathlib import Path
from typing import AsyncIterator

from ..config import get_settings


class TooLarge(Exception):
    pass


def root() -> Path:
    p = Path(get_settings().storage_dir)
    p.mkdir(parents=True, exist_ok=True)
    return p


def path_for(key: str) -> Path:
    if not key or "/" in key or ".." in key or not all(c.isalnum() or c in "-_." for c in key):
        raise ValueError("bad storage key")
    return root() / key


def new_key(ext: str) -> str:
    ext = ext.lower() if ext.lower() in (".mp4", ".mov", ".m4v", ".webm") else ".mp4"
    return secrets.token_hex(16) + ext


async def put_stream(chunks: AsyncIterator[bytes], ext: str, max_bytes: int) -> tuple[str, str, int]:
    key = new_key(ext)
    path = path_for(key)
    h, size = hashlib.sha256(), 0
    tmp = path.with_suffix(path.suffix + ".part")
    try:
        with open(tmp, "wb") as f:
            async for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise TooLarge()
                h.update(chunk)
                f.write(chunk)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return key, h.hexdigest(), size


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def delete(key: str) -> None:
    try:
        path_for(key).unlink(missing_ok=True)
    except ValueError:
        pass


def usage_bytes() -> int:
    return sum(p.stat().st_size for p in root().rglob("*") if p.is_file())


def tmp_dir() -> Path:
    """Scratch space for in-progress renders; anything here is disposable."""
    p = root() / "tmp"
    p.mkdir(exist_ok=True)
    return p


WARN_AT, BLOCK_AT = 0.80, 0.95


def capacity() -> dict:
    """Used / capacity of the media volume. Capacity is the smaller of the configured volume size and what the
    filesystem reports. At 80% the app warns; at 95% it refuses new uploads and renders (it never deletes originals
    to make room)."""
    s = get_settings()
    used = usage_bytes()
    cap = s.storage_capacity_mb * 1024 * 1024
    fs_free = None
    try:
        du = shutil.disk_usage(root())
        fs_free = du.free
        cap = min(cap, used + du.free)
    except OSError:
        pass
    pct = used / cap if cap else 1.0
    level = "full" if pct >= BLOCK_AT else "warn" if pct >= WARN_AT else "ok"
    msg = None
    if level == "warn":
        msg = (f"Storage is {round(pct * 100)}% full. Delete renders you no longer need or archive old uploads "
               "before it reaches 95%; originals are never deleted automatically.")
    elif level == "full":
        msg = (f"Storage is {round(pct * 100)}% full. New uploads and renders are paused until you free space "
               "(originals are never deleted automatically).")
    return {"used_bytes": used, "capacity_bytes": cap, "free_bytes": max(0, cap - used), "pct": round(pct, 4),
            "level": level, "message": msg, "persistent": s.storage_persistent, "fs_free_bytes": fs_free}


def can_store(nbytes: int) -> bool:
    c = capacity()
    return c["used_bytes"] + nbytes <= c["capacity_bytes"] * BLOCK_AT


def clean_temp(max_age_hours: float = 6) -> int:
    """Delete abandoned partial uploads (*.part) and scratch files. Never touches stored media."""
    import time
    cutoff = time.time() - max_age_hours * 3600
    n = 0
    for p in list(root().glob("*.part")) + list(tmp_dir().glob("*")):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
                n += 1
        except OSError:
            pass
    return n
