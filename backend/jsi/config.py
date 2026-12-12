"""Runtime settings. Secrets come only from environment variables set in Railway's UI."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


def _int(name: str, default: int) -> int:
    v = os.environ.get(name)
    return int(v) if v not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    database_url: str = ""
    auth_secret: str = ""
    token_enc_key: str = ""
    token_enc_key_previous: str = ""
    owner_password: str = ""
    owner_password_hash: str = ""
    vidiq_api_key: str = ""
    public_base_url: str = ""
    display_tz: str = "America/New_York"
    session_days: int = 30
    raw_retention_days: int = 90
    vidiq_monthly_credit_cap: int = 100
    vidiq_daily_credit_cap: int = 20
    vidiq_per_call_max: int = 10
    tiktok_url: str = "https://business-api.tiktok.com/open_mcp/tt-ads-mcp-organic-social"
    vidiq_url: str = "https://mcp.vidiq.com/mcp"
    static_dir: str = ""
    environment: str = "development"
    secret_values: tuple[str, ...] = field(default_factory=tuple)
    anthropic_api_key: str = ""
    humanizer_model: str = "claude-haiku-5-5"
    humanizer_monthly_calls: int = 300
    storage_dir: str = ""
    storage_persistent: bool = False
    storage_capacity_mb: int = 5000
    upload_max_mb: int = 500
    upload_retention_days: int = 30

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


def _db_url(raw: str) -> str:
    # Railway gives postgresql://; SQLAlchemy + psycopg3 wants postgresql+psycopg://
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    if raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    return raw


@lru_cache
def get_settings() -> Settings:
    e = os.environ
    base = e.get("PUBLIC_BASE_URL") or (
        f"https://{e['RAILWAY_PUBLIC_DOMAIN']}" if e.get("RAILWAY_PUBLIC_DOMAIN") else "http://localhost:8000"
    )
    secrets = tuple(
        v for v in (
            e.get("AUTH_SECRET"), e.get("TOKEN_ENC_KEY"), e.get("TOKEN_ENC_KEY_PREVIOUS"),
            e.get("OWNER_PASSWORD"), e.get("VIDIQ_API_KEY"), e.get("DATABASE_URL"),
            e.get("ANTHROPIC_API_KEY"), e.get("BUFFER_API_KEY"),
        ) if v and len(v) >= 6
    )
    return Settings(
        database_url=_db_url(e.get("DATABASE_URL", "")),
        auth_secret=e.get("AUTH_SECRET", ""),
        token_enc_key=e.get("TOKEN_ENC_KEY", ""),
        token_enc_key_previous=e.get("TOKEN_ENC_KEY_PREVIOUS", ""),
        owner_password=e.get("OWNER_PASSWORD", ""),
        owner_password_hash=e.get("OWNER_PASSWORD_HASH", ""),
        vidiq_api_key=e.get("VIDIQ_API_KEY", ""),
        public_base_url=base.rstrip("/"),
        display_tz=e.get("DISPLAY_TZ", "America/New_York"),
        session_days=_int("SESSION_DAYS", 30),
        raw_retention_days=_int("RAW_RETENTION_DAYS", 90),
        vidiq_monthly_credit_cap=_int("VIDIQ_MONTHLY_CREDIT_CAP", 100),
        vidiq_daily_credit_cap=_int("VIDIQ_DAILY_CREDIT_CAP", 20),
        vidiq_per_call_max=_int("VIDIQ_PER_CALL_MAX", 10),
        static_dir=e.get("STATIC_DIR", ""),
        environment=e.get("JSI_ENV", "production" if e.get("RAILWAY_ENVIRONMENT") else "development"),
        secret_values=secrets,
        anthropic_api_key=e.get("ANTHROPIC_API_KEY", ""),
        humanizer_model=e.get("HUMANIZER_MODEL", "claude-haiku-5-5"),
        humanizer_monthly_calls=_int("HUMANIZER_MONTHLY_CALLS", 300),
        # A Railway volume mounted at STORAGE_DIR keeps uploads across restarts; without one, files are temporary.
        storage_dir=e.get("STORAGE_DIR") or e.get("RAILWAY_VOLUME_MOUNT_PATH") or "/tmp/jsi-media",
        storage_persistent=bool(e.get("RAILWAY_VOLUME_MOUNT_PATH") or e.get("STORAGE_PERSISTENT")),
        storage_capacity_mb=_int("STORAGE_CAPACITY_MB", 5000),
        upload_max_mb=_int("UPLOAD_MAX_MB", 500),
        upload_retention_days=_int("UPLOAD_RETENTION_DAYS", 30),
    )
