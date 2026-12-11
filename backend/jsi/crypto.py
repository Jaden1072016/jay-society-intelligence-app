"""AES-256-GCM encryption for tokens and OAuth client material.

Key = HKDF-SHA256(TOKEN_ENC_KEY). Each record has a unique 96-bit nonce and is bound to a
purpose string as associated data. TOKEN_ENC_KEY_PREVIOUS allows decrypt-during-rotation.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import get_settings


class CryptoError(RuntimeError):
    pass


def _derive(raw: str) -> bytes:
    if not raw or len(raw) < 32:
        raise CryptoError("TOKEN_ENC_KEY missing or shorter than 32 characters")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"jsi-token-store-v1", info=b"aes-gcm").derive(raw.encode())


def key_id(raw: str) -> str:
    return hashlib.sha256(("jsi-kid:" + raw).encode()).hexdigest()[:12]


def encrypt_json(obj: Any, purpose: str) -> tuple[str, str]:
    s = get_settings()
    key = _derive(s.token_enc_key)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, json.dumps(obj).encode(), purpose.encode())
    return base64.b64encode(nonce + ct).decode(), key_id(s.token_enc_key)


def decrypt_json(blob: str, purpose: str, kid: str | None = None) -> Any:
    s = get_settings()
    raw = base64.b64decode(blob)
    nonce, ct = raw[:12], raw[12:]
    for k in (s.token_enc_key, s.token_enc_key_previous):
        if not k:
            continue
        if kid and key_id(k) != kid:
            continue
        try:
            return json.loads(AESGCM(_derive(k)).decrypt(nonce, ct, purpose.encode()))
        except Exception:  # noqa: BLE001 - try next key
            continue
    raise CryptoError("unable to decrypt record with configured keys")


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()
