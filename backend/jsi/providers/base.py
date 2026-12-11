"""Provider interfaces and capability registry (spec section 3).

Each logical interface is served by a concrete adapter with a declared capability list, health,
cost model and staleness. Unavailable capabilities are reported as such; callers must handle it.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Capability:
    key: str
    interface: str  # OwnAccountProvider|DiscoveryProvider|CreatorIntelProvider|InspirationAnalysisProvider|WritingProvider|MediaProvider|PublishingProvider
    provider: str  # tiktok|vidiq|internal|buffer|anthropic
    tool: str | None
    cost: str  # "free" or "N credits"
    status: str  # verified|unverified|unavailable|disabled
    note: str = ""
    freshness: str = ""


CAPABILITIES: list[Capability] = [
    Capability("account_metrics", "OwnAccountProvider", "tiktok", "account_user_get", "free", "verified",
               "Daily metrics, audience ages/genders/countries (separate distributions), hourly follower activity "
               "(timezone unverified)", "24-48 h provider latency"),
    Capability("own_videos", "OwnAccountProvider", "tiktok", "account_user_post_list_get", "free", "verified",
               "Per-video reach, watch time, completion, retention curve, traffic sources, viewer types",
               "24-48 h latency; stops updating after 365 days"),
    Capability("own_comments", "OwnAccountProvider", "tiktok", "account_user_comment_list_get", "free", "verified",
               "Comment text for questions/ideas; commenter identity is not stored"),
    Capability("comment_replies", "OwnAccountProvider", "tiktok", "account_user_comment_reply_list_get", "free",
               "unverified", "Not yet tested"),
    Capability("trending_searches", "DiscoveryProvider", "tiktok", "discovery_search", "free", "verified",
               "Top search keywords, general and personalized. No search volume; geography unspecified"),
    Capability("related_searches", "DiscoveryProvider", "tiktok", "discovery_search_recommend_get", "free", "verified",
               "20 related search phrases for a seed"),
    Capability("hashtag_suggestions", "DiscoveryProvider", "tiktok", "account_user_hashtag_suggestion_get", "free",
               "verified", "Lifetime post/view counts (not daily traffic); momentum only from our own snapshots"),
    Capability("cml_chart", "DiscoveryProvider", "tiktok", "discovery_cml_list_get", "free", "verified",
               "Commercial Music Library chart with rank history. Not every trending sound"),
    Capability("cml_examples", "DiscoveryProvider", "tiktok", "discovery_cml_post_list_get", "free", "verified",
               "Example videos for a track; some tracks return none; no view counts"),
    Capability("category_benchmarks", "DiscoveryProvider", "tiktok", "account_user_benchmark_get", "free", "verified",
               "Weak business-category context, not a target or competitor baseline"),
    Capability("post_settings", "PublishingProvider", "tiktok", "account_user_post_setting_get", "free", "verified",
               "Allowed privacy/interaction settings and max duration (preflight only)"),
    Capability("creator_history", "CreatorIntelProvider", "vidiq", "vidiq_tiktok_profile_videos", "5 credits",
               "verified", "Recent videos for a public handle (8 per page observed)"),
    Capability("creator_profile", "CreatorIntelProvider", "vidiq", "vidiq_tiktok_profile", "5 credits", "unverified"),
    Capability("outlier_search", "CreatorIntelProvider", "vidiq", "vidiq_instagram_tiktok_outlier_search", "5 credits",
               "unverified", "Must be verified on the API-key surface before Phase 3 relies on it"),
    Capability("creator_discovery", "CreatorIntelProvider", "vidiq", "vidiq_tiktok_account_discovery", "10 credits",
               "unverified"),
    Capability("sound_trends", "DiscoveryProvider", "vidiq", "vidiq_tiktok_trending_sound_search", "5 credits",
               "unverified"),
    Capability("shortform_breakdown", "InspirationAnalysisProvider", "vidiq", "vidiq_watch_shortform_content",
               "10 credits", "unverified", "Listed in Claude connector; API-key availability not yet verified"),
    Capability("vidiq_balance", "CreatorIntelProvider", "vidiq", "vidiq_balance", "free", "verified"),
    Capability("publish_native", "PublishingProvider", "tiktok", "account_user_post_publish", "free", "disabled",
               "Separate gated milestone; draft-to-inbox untested; requires verified video-hosting domain"),
    Capability("publish_buffer", "PublishingProvider", "buffer", None, "Free plan", "unavailable",
               "Not connected; documented but untested"),
    Capability("writing", "WritingProvider", "anthropic", None, "API usage", "unavailable",
               "Needs an AI API key with a spend cap (Phase 4)"),
    Capability("media_render", "MediaProvider", "internal", "ffmpeg", "compute", "unavailable",
               "Phase 5; needs owner approval for a media worker"),
]


def capability_table() -> list[dict]:
    return [c.__dict__ for c in CAPABILITIES]
