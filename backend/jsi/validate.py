"""Validation for owner-editable settings (audience profile, categories, vidIQ plan)."""
from __future__ import annotations

import re

PLAN_LIMITS = {"reserve_credits": (0, 200), "release_days": (0, 7), "sweep_every_days": (1, 60), "topic_every_days": (1, 30),
               "bootstrap_credits": (0, 100), "verify_per_day": (0, 4), "topic_results": (5, 100),
               "topic_outlier_min": (1.0, 50.0), "contrast_per_week": (0, 3),
               "influencer_every_days": (1, 60)}
LEGACY_PLAN = {"reserve_share", "topic_followers_max"}  # retired fields, dropped on save
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,23}$")
PREF_LIMITS = {"max_ideas": (1, 10), "max_gaming_ideas": (0, 10), "min_originality": (0.0, 1.0), "min_score": (0, 100)}
GENDERS = {"mixed", "mostly male", "mostly female"}


class Invalid(ValueError):
    pass


def _num(v, lo, hi, name):
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
        raise Invalid(f"{name} must be between {lo} and {hi}")
    return v


def _text(v, name, max_len=400, required=True):
    if not isinstance(v, str) or (required and not v.strip()) or len(v) > max_len:
        raise Invalid(f"{name} must be text (up to {max_len} characters)")
    return v.strip()


def _terms(v, name, max_items=60, required=False):
    if not isinstance(v, list) or len(v) > max_items or not all(isinstance(t, str) and 0 < len(t.strip()) <= 60 for t in v):
        raise Invalid(f"{name} must be a list of short phrases (max {max_items})")
    out = list(dict.fromkeys(t.strip().lower() for t in v))
    if required and not out:
        raise Invalid(f"{name} needs at least one phrase")
    return out


def _ages(v, name):
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(a, int) and not isinstance(a, bool) for a in v)
            and 13 <= v[0] <= v[1] <= 65):
        raise Invalid(f"{name} must be [from, to] between 13 and 65")
    return v


def plan(value):
    if not isinstance(value, dict):
        raise Invalid("Plan must be an object")
    value = {k: v for k, v in value.items() if k not in LEGACY_PLAN}
    for k, v in value.items():
        if k not in PLAN_LIMITS:
            raise Invalid(f"Unknown plan field: {k}")
        _num(v, *PLAN_LIMITS[k], k)
    return value


def profile(value):
    if not isinstance(value, dict):
        raise Invalid("Profile must be an object")
    from .seed import PROFILE_VERSION
    out = dict(value)
    out["version"] = PROFILE_VERSION  # an owner edit is never overwritten by a later default upgrade
    out["brand"] = _text(value.get("brand", ""), "brand", 600)
    if value.get("country") not in ("US",) and not (isinstance(value.get("country"), str) and re.match(r"^[A-Z]{2}$", value["country"])):
        raise Invalid("country must be a 2-letter code like US")
    if not isinstance(value.get("language"), str) or not re.match(r"^[a-z]{2}$", value["language"]):
        raise Invalid("language must be a 2-letter code like en")
    out["age_range"] = _ages(value.get("age_range"), "age_range")
    out["interests"] = _terms(value.get("interests", []), "interests", 30, required=True)
    out["exclude_terms"] = _terms(value.get("exclude_terms", []), "exclude_terms", 120)
    out["sensitive_terms"] = _terms(value.get("sensitive_terms", []), "sensitive_terms", 120)
    out["known_creators"] = _terms(value.get("known_creators", []), "known_creators", 150)
    prefs = value.get("content_preferences") or {}
    if not isinstance(prefs, dict):
        raise Invalid("content_preferences must be an object")
    unknown = set(prefs) - set(PREF_LIMITS)
    if unknown:
        raise Invalid(f"Unknown content preference: {sorted(unknown)[0]}")
    out["content_preferences"] = {k: _num(v, *PREF_LIMITS[k], k) for k, v in prefs.items()}
    if value.get("growth_goal", "new_audience") not in ("new_audience", "current_followers", "both"):
        raise Invalid("growth_goal must be new_audience, current_followers or both")
    return out


def categories(value):
    if not isinstance(value, dict):
        raise Invalid("Categories must be an object")
    from .seed import CATEGORIES_VERSION
    out = {"_version": CATEGORIES_VERSION}
    enabled = 0
    for key, c in value.items():
        if key.startswith("_"):
            continue
        if not KEY_RE.match(key):
            raise Invalid(f"Category key {key!r}: lowercase letters, digits and _")
        if not isinstance(c, dict):
            raise Invalid(f"{key}: must be an object")
        aud = c.get("audience") or {}
        if not isinstance(aud, dict):
            raise Invalid(f"{key}: audience must be an object")
        if aud.get("gender", "mixed") not in GENDERS:
            raise Invalid(f"{key}: audience gender must be one of {sorted(GENDERS)}")
        item = dict(c)
        item["label"] = _text(c.get("label", ""), f"{key}.label", 80)
        item["research_query"] = _text(c.get("research_query", ""), f"{key}.research_query", 500)
        item["audience"] = {"ages": _ages(aud.get("ages", [18, 29]), f"{key}.audience.ages"),
                            "gender": aud.get("gender", "mixed"),
                            "interests": _terms(aud.get("interests", []), f"{key}.audience.interests", 20)}
        item["include_terms"] = _terms(c.get("include_terms", []), f"{key}.include_terms", required=True)
        item["weak_terms"] = _terms(c.get("weak_terms", []), f"{key}.weak_terms")
        item["seeds"] = _terms(c.get("seeds", []), f"{key}.seeds", 10)
        item["priority"] = int(_num(c.get("priority", 2), 1, 3, f"{key}.priority"))
        item["feasibility"] = _num(c.get("feasibility", 0.7), 0.0, 1.0, f"{key}.feasibility")
        item["enabled"] = bool(c.get("enabled", True))
        item["research_weight"] = _num(c.get("research_weight", 5), 0, 100, f"{key}.research_weight")
        enabled += item["enabled"]
        out[key] = item
    if not enabled:
        raise Invalid("Keep at least one category enabled")
    if len(out) > 31:
        raise Invalid("At most 30 categories")
    return out


AI_MODELS = {"claude-haiku-5-5", "claude-sonnet-5-5"}


def ai_engine(value):
    """Owner switch + dollar caps for the AI layer. Caps are hard-limited to keep it inside the app budget."""
    if not isinstance(value, dict):
        raise Invalid("ai_engine must be an object")
    unknown = set(value) - {"enabled", "model", "ideas_model", "monthly_usd_cap", "daily_usd_cap", "max_ideas", "mode",
                            "compare_ai_slots"}
    if unknown:
        raise Invalid(f"unknown ai_engine field(s): {', '.join(sorted(unknown))}")
    out = {}
    if "enabled" in value:
        if not isinstance(value["enabled"], bool):
            raise Invalid("enabled must be true or false")
        out["enabled"] = value["enabled"]
    for k in ("model", "ideas_model"):
        if k in value:
            if value[k] not in AI_MODELS:
                raise Invalid(f"{k} must be one of {', '.join(sorted(AI_MODELS))}")
            out[k] = value[k]
    if "monthly_usd_cap" in value:
        # the owner approved at most $2 a month for the AI layer; raising it needs a code change and their approval
        out["monthly_usd_cap"] = _num(value["monthly_usd_cap"], 0, 2, "monthly_usd_cap")
    if "daily_usd_cap" in value:
        out["daily_usd_cap"] = _num(value["daily_usd_cap"], 0, 0.5, "daily_usd_cap")
    if "mode" in value:
        if value["mode"] not in ("auto", "compare", "full"):
            raise Invalid("mode must be auto, compare or full")
        out["mode"] = value["mode"]
    if "compare_ai_slots" in value:
        out["compare_ai_slots"] = int(_num(value["compare_ai_slots"], 1, 5, "compare_ai_slots"))
    if "max_ideas" in value:
        out["max_ideas"] = int(_num(value["max_ideas"], 0, 5, "max_ideas"))
    return out


CHECKS = {"vidiq_plan": plan, "audience_profile": profile, "categories": categories, "ai_engine": ai_engine}
