"""Private media storage on the local filesystem (a Railway volume in production). Keys are random;
paths are never derived from user input, and files are only ever served to the signed-in owner."""
from __future__ import annotations

import hashlib
import os
import secrets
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
    return sum(p.stat().st_size for p in root().glob("*") if p.is_file())
