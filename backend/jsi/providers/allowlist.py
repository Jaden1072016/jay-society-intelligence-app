"""Explicit READ allowlists. Anything not listed is refused before network I/O.

Write tools (publish, upload, comment create/delete/hide/like, ad authorization, tracked-hashtag
changes) are deliberately absent. Publishing will use a separate client with its own narrow
write allowlist, disabled by default (spec section 11).
"""
from __future__ import annotations

TIKTOK_READ: frozenset[str] = frozenset({
    "account_user_get",
    "account_user_post_list_get",
    "account_user_comment_list_get",
    "account_user_comment_reply_list_get",
    "account_user_hashtag_suggestion_get",
    "account_user_benchmark_get",
    "account_user_post_setting_get",
    "discovery_search",
    "discovery_search_recommend_get",
    "discovery_cml_list_get",
    "discovery_cml_post_list_get",
    "account_user_mention_post_list_get",
    "account_user_mention_comment_list_get",
    "account_user_mention_top_hashtag_list_get",
    "account_user_mention_top_word_list_get",
})

# vidIQ: research tools only. Costs come from the live tool catalog (parsed "Cost: N credit(s)");
# a tool whose cost cannot be determined is treated as costing PER_CALL_MAX+1 => refused.
VIDIQ_READ: frozenset[str] = frozenset({
    "vidiq_balance",
    "vidiq_tiktok_profile",
    "vidiq_tiktok_profile_videos",
    "vidiq_tiktok_account_discovery",
    "vidiq_instagram_tiktok_outlier_search",
    "vidiq_tiktok_comment_list",
    "vidiq_tiktok_trending_sound_search",
    "vidiq_watch_shortform_content",
    "vidiq_job_poll",
})
# Tools known to be free per Phase 0 observation / provider descriptions.
VIDIQ_FREE: frozenset[str] = frozenset({"vidiq_balance", "vidiq_job_poll"})

WRITE_MARKERS = ("publish", "create", "delete", "update", "upload", "reply", "add", "remove", "save",
                 "authorize_update", "visibility", "like_update", "generate", "compose", "edit")


def allowlist_for(provider: str) -> frozenset[str]:
    return {"tiktok": TIKTOK_READ, "vidiq": VIDIQ_READ}.get(provider, frozenset())


def looks_like_write(name: str) -> bool:
    n = name.lower()
    return any(m in n for m in WRITE_MARKERS) and not n.endswith("_get") and not n.endswith("_list")
