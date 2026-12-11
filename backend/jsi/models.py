"""Database schema. All timestamps are timezone-aware UTC.

Observation tables keep: observed_at (when we asked), provider_as_of (nullable, when the
provider says the metric applies), source_call_id (lineage to provider_calls). Missing metrics
are stored as NULL, never 0.
"""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


TS = DateTime(timezone=True)


# ---------------------------------------------------------------- auth & security
class OwnerSession(Base):
    __tablename__ = "owner_sessions"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now())
    expires_at: Mapped[dt.datetime] = mapped_column(TS)
    last_seen_at: Mapped[dt.datetime | None] = mapped_column(TS)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(TS)


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ip_hash: Mapped[str] = mapped_column(String(64), index=True)
    at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now(), index=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now(), index=True)
    actor: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(80))
    target: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict | None] = mapped_column(JSONB)


# ---------------------------------------------------------------- providers
class ProviderConnection(Base):
    __tablename__ = "provider_connections"
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), default="disconnected")  # connected|disconnected|error|needs_reconnect
    server_name: Mapped[str | None] = mapped_column(String(120))
    server_version: Mapped[str | None] = mapped_column(String(40))
    tool_count: Mapped[int | None] = mapped_column(Integer)
    last_ok_at: Mapped[dt.datetime | None] = mapped_column(TS)
    last_error_at: Mapped[dt.datetime | None] = mapped_column(TS)
    last_error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSONB)
    updated_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class ToolCatalog(Base):
    __tablename__ = "tool_catalog"
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), primary_key=True)
    description: Mapped[str | None] = mapped_column(Text)
    input_schema: Mapped[dict | None] = mapped_column(JSONB)
    stated_cost: Mapped[int | None] = mapped_column(Integer)  # parsed from provider description
    access: Mapped[str] = mapped_column(String(16), default="blocked")  # read|blocked (writes are never 'read')
    first_seen_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now())
    last_seen_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now())
    present: Mapped[bool] = mapped_column(Boolean, default=True)


class OAuthClient(Base):
    __tablename__ = "oauth_clients"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    redirect_uri: Mapped[str] = mapped_column(Text)
    client_enc: Mapped[str] = mapped_column(Text)  # AES-GCM {client_id}
    key_id: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now())
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class OAuthState(Base):
    __tablename__ = "oauth_states"
    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("owner_sessions.id", ondelete="CASCADE"))
    client_row_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("oauth_clients.id"))
    verifier_enc: Mapped[str] = mapped_column(Text)
    key_id: Mapped[str] = mapped_column(String(16))
    redirect_uri: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now())
    expires_at: Mapped[dt.datetime] = mapped_column(TS)
    used_at: Mapped[dt.datetime | None] = mapped_column(TS)


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    client_row_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("oauth_clients.id"))
    ciphertext: Mapped[str] = mapped_column(Text)  # AES-GCM {access_token, refresh_token}
    key_id: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str | None] = mapped_column(Text)
    access_expires_at: Mapped[dt.datetime | None] = mapped_column(TS)
    refresh_expires_at: Mapped[dt.datetime | None] = mapped_column(TS)
    obtained_at: Mapped[dt.datetime] = mapped_column(TS)
    refreshed_at: Mapped[dt.datetime | None] = mapped_column(TS)
    refresh_count: Mapped[int] = mapped_column(Integer, default=0)
    last_refresh_error: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)


class ProviderCall(Base):
    __tablename__ = "provider_calls"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    tool: Mapped[str] = mapped_column(String(120), index=True)
    params: Mapped[dict | None] = mapped_column(JSONB)  # sanitized request params
    started_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now(), index=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))  # ok|empty|provider_error|transport_error|refused|malformed
    error_class: Mapped[str | None] = mapped_column(String(200))
    provider_request_id: Mapped[str | None] = mapped_column(String(80))
    credits_reserved: Mapped[int] = mapped_column(Integer, default=0)
    credits_used: Mapped[int | None] = mapped_column(Integer)
    schema_version: Mapped[str | None] = mapped_column(String(40))
    job_run_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("job_runs.id", ondelete="SET NULL"))
    payload_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("raw_payloads.id", ondelete="SET NULL"))


class RawPayload(Base):
    __tablename__ = "raw_payloads"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32))
    tool: Mapped[str] = mapped_column(String(120))
    observed_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now())
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict | list | None] = mapped_column(JSONB)  # sanitized (no secrets, no 3rd-party PII)
    expires_at: Mapped[dt.datetime] = mapped_column(TS, index=True)
    source: Mapped[str] = mapped_column(String(16), default="live")  # live|import


class Budget(Base):
    __tablename__ = "budgets"
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    monthly_cap: Mapped[int] = mapped_column(Integer)
    daily_cap: Mapped[int] = mapped_column(Integer)
    per_call_max: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    provider_balance: Mapped[int | None] = mapped_column(Integer)
    provider_balance_at: Mapped[dt.datetime | None] = mapped_column(TS)
    provider_reset_at: Mapped[dt.datetime | None] = mapped_column(TS)
    provider_details: Mapped[dict | None] = mapped_column(JSONB)
    updated_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class CreditLedger(Base):
    __tablename__ = "credit_ledger"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now(), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # reserve|commit|release
    amount: Mapped[int] = mapped_column(Integer)
    call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))
    reservation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    note: Mapped[str | None] = mapped_column(String(200))


class JobRun(Base):
    __tablename__ = "job_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job: Mapped[str] = mapped_column(String(64), index=True)
    trigger: Mapped[str] = mapped_column(String(16), default="cron")  # cron|manual
    started_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now(), index=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(TS)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|ok|partial|failed|skipped
    summary: Mapped[dict | None] = mapped_column(JSONB)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict | list | None] = mapped_column(JSONB)
    updated_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


# ---------------------------------------------------------------- own account (TikTok)
class AccountSnapshot(Base):
    """Profile-level lifetime values + audience distributions at one observation."""
    __tablename__ = "account_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    observed_at: Mapped[dt.datetime] = mapped_column(TS, index=True)
    username: Mapped[str | None] = mapped_column(String(80))
    display_name: Mapped[str | None] = mapped_column(String(120))
    followers_count: Mapped[int | None] = mapped_column(Integer)
    following_count: Mapped[int | None] = mapped_column(Integer)
    total_likes: Mapped[int | None] = mapped_column(BigInteger)
    videos_count: Mapped[int | None] = mapped_column(Integer)
    is_business_account: Mapped[bool | None] = mapped_column(Boolean)
    has_advanced_access: Mapped[bool | None] = mapped_column(Boolean)
    audience_ages: Mapped[list | None] = mapped_column(JSONB)
    audience_genders: Mapped[list | None] = mapped_column(JSONB)
    audience_countries: Mapped[list | None] = mapped_column(JSONB)
    audience_cities: Mapped[list | None] = mapped_column(JSONB)
    source_call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))


class AccountDaily(Base):
    """Per-day metrics as reported by account_user_get `metrics[]`. Latest observation wins,
    unless it is zero-filled where a previous non-null existed (kept in `stale_overrides`)."""
    __tablename__ = "account_daily"
    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    video_views: Mapped[int | None] = mapped_column(Integer)
    unique_video_views: Mapped[int | None] = mapped_column(Integer)
    profile_views: Mapped[int | None] = mapped_column(Integer)
    likes: Mapped[int | None] = mapped_column(Integer)
    comments: Mapped[int | None] = mapped_column(Integer)
    shares: Mapped[int | None] = mapped_column(Integer)
    followers_count: Mapped[int | None] = mapped_column(Integer)
    daily_new_followers: Mapped[int | None] = mapped_column(Integer)
    daily_lost_followers: Mapped[int | None] = mapped_column(Integer)
    daily_total_followers: Mapped[int | None] = mapped_column(Integer)
    engaged_audience: Mapped[int | None] = mapped_column(Integer)
    bio_link_clicks: Mapped[int | None] = mapped_column(Integer)
    audience_activity: Mapped[list | None] = mapped_column(JSONB)  # hourly; timezone unverified
    first_observed_at: Mapped[dt.datetime] = mapped_column(TS)
    last_observed_at: Mapped[dt.datetime] = mapped_column(TS)
    source_call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))
    stale_overrides: Mapped[dict | None] = mapped_column(JSONB)


class OwnVideo(Base):
    __tablename__ = "own_videos"
    item_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    create_time: Mapped[dt.datetime | None] = mapped_column(TS, index=True)
    caption: Mapped[str | None] = mapped_column(Text)
    video_duration: Mapped[float | None] = mapped_column(Float)
    media_type: Mapped[str | None] = mapped_column(String(24))
    share_url: Mapped[str | None] = mapped_column(Text)
    embed_url: Mapped[str | None] = mapped_column(Text)
    thumbnail_url: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(40))  # owner-assigned
    first_seen_at: Mapped[dt.datetime] = mapped_column(TS)
    last_seen_at: Mapped[dt.datetime] = mapped_column(TS)
    missing_since: Mapped[dt.datetime | None] = mapped_column(TS)  # disappeared from provider list


class OwnVideoSnapshot(Base):
    __tablename__ = "own_video_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    item_id: Mapped[str] = mapped_column(String(40), ForeignKey("own_videos.item_id", ondelete="CASCADE"), index=True)
    observed_at: Mapped[dt.datetime] = mapped_column(TS, index=True)
    confirmed_until: Mapped[dt.datetime] = mapped_column(TS)  # later identical observations extend this
    age_hours: Mapped[float | None] = mapped_column(Float)
    metrics_hash: Mapped[str] = mapped_column(String(64))
    video_views: Mapped[int | None] = mapped_column(BigInteger)
    reach: Mapped[int | None] = mapped_column(BigInteger)
    likes: Mapped[int | None] = mapped_column(Integer)
    comments: Mapped[int | None] = mapped_column(Integer)
    shares: Mapped[int | None] = mapped_column(Integer)
    favorites: Mapped[int | None] = mapped_column(Integer)
    new_followers: Mapped[int | None] = mapped_column(Integer)
    profile_views: Mapped[int | None] = mapped_column(Integer)
    total_time_watched: Mapped[float | None] = mapped_column(Float)
    average_time_watched: Mapped[float | None] = mapped_column(Float)
    full_video_watched_rate: Mapped[float | None] = mapped_column(Float)
    impression_sources: Mapped[list | None] = mapped_column(JSONB)
    audience_types: Mapped[list | None] = mapped_column(JSONB)
    audience_countries: Mapped[list | None] = mapped_column(JSONB)
    audience_genders: Mapped[list | None] = mapped_column(JSONB)
    retention: Mapped[list | None] = mapped_column(JSONB)
    engagement_likes: Mapped[list | None] = mapped_column(JSONB)
    zero_filled: Mapped[bool] = mapped_column(Boolean, default=False)
    source_call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))


class CommentInsight(Base):
    """Own-video comments reduced to text signals; no commenter identity is stored."""
    __tablename__ = "comment_insights"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    item_id: Mapped[str] = mapped_column(String(40), index=True)
    comment_key: Mapped[str] = mapped_column(String(64))  # sha256 of provider comment id
    observed_at: Mapped[dt.datetime] = mapped_column(TS)
    created_at: Mapped[dt.datetime | None] = mapped_column(TS)
    text: Mapped[str] = mapped_column(Text)
    likes: Mapped[int | None] = mapped_column(Integer)
    replies: Mapped[int | None] = mapped_column(Integer)
    is_question: Mapped[bool] = mapped_column(Boolean, default=False)
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("item_id", "comment_key"),)


# ---------------------------------------------------------------- discovery snapshots
class SearchSnapshot(Base):
    __tablename__ = "search_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    observed_at: Mapped[dt.datetime] = mapped_column(TS, index=True)
    kind: Mapped[str] = mapped_column(String(16))  # general|personalized|related
    seed: Mapped[str | None] = mapped_column(String(255))
    keywords: Mapped[list] = mapped_column(JSONB)  # ordered as returned (rank = index+1)
    source_call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))
    __table_args__ = (Index("ix_search_kind_seed_time", "kind", "seed", "observed_at"),)


class HashtagSnapshot(Base):
    __tablename__ = "hashtag_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    observed_at: Mapped[dt.datetime] = mapped_column(TS, index=True)
    seed: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(160), index=True)
    rank: Mapped[int | None] = mapped_column(Integer)
    post_count: Mapped[int | None] = mapped_column(BigInteger)  # lifetime, not daily
    view_count: Mapped[int | None] = mapped_column(BigInteger)  # lifetime, not daily
    source_call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))


class SoundSnapshot(Base):
    """TikTok Commercial Music Library chart (not every trending sound)."""
    __tablename__ = "sound_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    observed_at: Mapped[dt.datetime] = mapped_column(TS, index=True)
    country: Mapped[str] = mapped_column(String(8))
    date_range: Mapped[str] = mapped_column(String(8))
    commercial_music_id: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str | None] = mapped_column(String(300))
    artist: Mapped[str | None] = mapped_column(String(300))
    genres: Mapped[list | None] = mapped_column(JSONB)
    rank: Mapped[int | None] = mapped_column(Integer)
    duration: Mapped[int | None] = mapped_column(Integer)
    rank_history: Mapped[list | None] = mapped_column(JSONB)
    preview_url: Mapped[str | None] = mapped_column(Text)
    thumbnail_url: Mapped[str | None] = mapped_column(Text)
    source_call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))


class SoundExample(Base):
    __tablename__ = "sound_examples"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    commercial_music_id: Mapped[str] = mapped_column(String(40), index=True)
    video_id: Mapped[str] = mapped_column(String(40))
    share_url: Mapped[str | None] = mapped_column(Text)
    observed_at: Mapped[dt.datetime] = mapped_column(TS)
    __table_args__ = (UniqueConstraint("commercial_music_id", "video_id"),)


class CategoryBenchmark(Base):
    __tablename__ = "category_benchmarks"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    observed_at: Mapped[dt.datetime] = mapped_column(TS, index=True)
    business_category: Mapped[str] = mapped_column(String(48))
    metrics: Mapped[dict] = mapped_column(JSONB)
    source_call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))


class PostSettingSnapshot(Base):
    __tablename__ = "post_setting_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    observed_at: Mapped[dt.datetime] = mapped_column(TS)
    settings: Mapped[dict] = mapped_column(JSONB)


# ---------------------------------------------------------------- creators / watchlist
class Creator(Base):
    __tablename__ = "creators"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    handle: Mapped[str] = mapped_column(String(80), unique=True)  # normalized lowercase, no @
    label: Mapped[str | None] = mapped_column(String(120))  # owner's name for them
    role: Mapped[str] = mapped_column(String(16), default="inspiration")  # inspiration|comparable
    tier: Mapped[str | None] = mapped_column(String(16))  # <5K|5-25K|25-100K|100K+ (observed)
    categories: Mapped[list | None] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(String(16), default="owner")  # seed|owner|import|discovered
    verified: Mapped[bool] = mapped_column(Boolean, default=False)  # handle confirmed against provider
    verified_at: Mapped[dt.datetime | None] = mapped_column(TS)
    followers: Mapped[int | None] = mapped_column(BigInteger)
    followers_at: Mapped[dt.datetime | None] = mapped_column(TS)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    last_collected_at: Mapped[dt.datetime | None] = mapped_column(TS)
    created_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now())


class CompetitorVideoSnapshot(Base):
    __tablename__ = "competitor_video_snapshots"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    creator_handle: Mapped[str] = mapped_column(String(80), index=True)
    video_id: Mapped[str] = mapped_column(String(40), index=True)
    observed_at: Mapped[dt.datetime] = mapped_column(TS)
    posted_at: Mapped[dt.datetime | None] = mapped_column(TS)
    views: Mapped[int | None] = mapped_column(BigInteger)
    likes: Mapped[int | None] = mapped_column(BigInteger)
    comments: Mapped[int | None] = mapped_column(BigInteger)
    shares: Mapped[int | None] = mapped_column(BigInteger)
    saves: Mapped[int | None] = mapped_column(BigInteger)
    duration_s: Mapped[float | None] = mapped_column(Float)
    caption: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(16), default="vidiq")
    source_call_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("provider_calls.id", ondelete="SET NULL"))
    __table_args__ = (UniqueConstraint("video_id", "observed_at"),)


# ---------------------------------------------------------------- intelligence outputs
class RadarRun(Base):
    """One Daily Content Radar build (America/New_York date)."""
    __tablename__ = "radar_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    date_et: Mapped[dt.date] = mapped_column(Date, index=True)
    built_at: Mapped[dt.datetime] = mapped_column(TS, server_default=func.now())
    inputs: Mapped[dict | None] = mapped_column(JSONB)  # data freshness + counts used
    timing: Mapped[dict | None] = mapped_column(JSONB)  # posting-time recommendation
    algorithm_version: Mapped[str] = mapped_column(String(16), default="radar-1")


class RadarIdea(Base):
    __tablename__ = "radar_ideas"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("radar_runs.id", ondelete="CASCADE"), index=True)
    rank: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(24))  # search_trend|sound|creator_format|own_winner
    title: Mapped[str] = mapped_column(String(300))
    action: Mapped[str] = mapped_column(Text)  # the one-line "do this"
    hook: Mapped[str | None] = mapped_column(Text)  # AI-suggested / template (labelled)
    score: Mapped[float] = mapped_column(Float)
    confidence: Mapped[str] = mapped_column(String(12))  # high|medium|low
    components: Mapped[dict] = mapped_column(JSONB)  # each: {value, weight, label: measured|estimated|hypothesis|missing}
    evidence: Mapped[list] = mapped_column(JSONB)  # [{text, label, source, observed_at, ref}]
    hashtags: Mapped[list | None] = mapped_column(JSONB)
    keywords: Mapped[list | None] = mapped_column(JSONB)
    sound: Mapped[dict | None] = mapped_column(JSONB)
    post_time_et: Mapped[str | None] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(12), default="new")  # new|saved|dismissed|used
