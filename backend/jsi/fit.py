"""Brand and ideal-viewer fit: the mandatory eligibility gate in front of every recommendation.

An idea or research result is eligible only if
  1. it clearly belongs to one of the owner's categories (at least one category term, not just "funny"),
  2. its description does not match an excluded (off-brand) topic,
  3. it is not built on sensitive phrasing, and
  4. its audience plausibly matches the ideal viewer (US / English-speaking, roughly 18-29), using vidIQ's
     per-video audience notes when available. Each category has its own audience, so a dance format is not
     judged against the GTA audience.
Terms are matched as whole words (a trailing s/es is allowed), so "monkey" alone does not mean Monkey app and
"games" in "Hunger Games" is not gaming.
"""
from __future__ import annotations

import re
from functools import lru_cache

KID_WORDS = ("children", "kids", "toddler", "parents", "moms", "13-17", "under 18", "preteen", "tween")
YOUNG_ADULT_WORDS = ("gen z", "genz", "millennial", "young adult", "18-", "16-", "college", "teens and young adults",
                     "18 to", "20s")
US_WORDS = ("united states", "north america", "american", "us ", "usa", "u.s.")
ENGLISH_WORDS = ("english", "western", "global")


@lru_cache(maxsize=4096)
def _rx(term: str) -> re.Pattern:
    t = re.escape(term.lower().strip())
    return re.compile(rf"(?<![a-z0-9]){t}(?:s|es)?(?![a-z0-9])")


def _has(text: str, term: str) -> bool:
    return bool(_rx(term).search(text))


def norm(*parts) -> str:
    return " ".join(str(p) for p in parts if p).lower()


def post_text(post: dict) -> str:
    """Searchable text of a research result: vidIQ's description first (it says what the video is), then caption."""
    a = post.get("analysis") or {}
    hook = a.get("hook_0_3s") if isinstance(a.get("hook_0_3s"), dict) else {}
    fmt = a.get("format") if isinstance(a.get("format"), dict) else {}
    return norm(a.get("concept"), fmt.get("template"), fmt.get("style"), hook.get("visual"), hook.get("text"),
                post.get("caption"), a.get("niche"))


def describing_text(post: dict) -> str:
    """Only what describes the content (not hashtags, which are often spam like #hurricane on a comedy video)."""
    a = post.get("analysis") or {}
    fmt = a.get("format") if isinstance(a.get("format"), dict) else {}
    return norm(a.get("concept"), fmt.get("template")) or norm(post.get("caption"))


def match_categories(text: str, cats: dict) -> list[tuple[str, float, list[str]]]:
    """[(category, strength, matched_terms)] for categories with at least one strong term, strongest first."""
    out = []
    for key, c in cats.items():
        strong = [t for t in c.get("include_terms", []) if _has(text, t)]
        if not strong:
            continue
        weak = [t for t in c.get("weak_terms", []) if _has(text, t)]
        out.append((key, round(len(strong) + 0.25 * len(weak), 2), strong[:4]))
    out.sort(key=lambda x: (-x[1], cats[x[0]].get("priority", 2)))
    return out


def blocked(text: str, profile: dict) -> tuple[str | None, str | None]:
    """(kind, term): 'excluded' for an off-brand topic, 'sensitive' for phrasing we don't build ideas on."""
    for t in profile.get("exclude_terms", []):
        if _has(text, t):
            return "excluded", t
    for t in profile.get("sensitive_terms", []):
        if _has(text, t):
            return "sensitive", t
    return None, None


def viewer_fit(audience: dict | None, cat: dict, profile: dict) -> tuple[float, list[str]]:
    """0..1 match between a video's audience (vidIQ's notes) and the ideal viewer for that category."""
    reasons: list[str] = []
    if not isinstance(audience, dict) or not audience:
        return 0.6, ["audience of this video unknown"]
    region = (audience.get("culture_region") or "").lower() + " "
    demo = (audience.get("demographics") or "").lower()
    if any(w in region for w in US_WORDS):
        r = 1.0
        reasons.append("US audience")
    elif any(w in region for w in ENGLISH_WORDS):
        r = 0.75
        reasons.append("English-speaking audience")
    elif region.strip():
        r = 0.3
        reasons.append(f"audience is {audience.get('culture_region')}")
    else:
        r = 0.6
    if any(w in demo for w in KID_WORDS) and not any(w in demo for w in YOUNG_ADULT_WORDS):
        d = 0.25
        reasons.append("skews to kids/parents")
    elif any(w in demo for w in YOUNG_ADULT_WORDS):
        d = 1.0
        reasons.append("Gen Z / young adults")
    elif demo:
        d = 0.65
    else:
        d = 0.6
    want = (cat.get("audience") or {}).get("gender", "mixed")
    female_only = ("female" in demo or "women" in demo) and not any(w in demo for w in ("male,", " male", "men ", "mixed", "gender-neutral", "broad"))
    if want == "mostly male" and female_only:
        d *= 0.75
        reasons.append("skews female (this category's viewers skew male)")
    return round(0.5 * r + 0.5 * d, 3), reasons


def assess_post(post: dict, cats: dict, profile: dict, prefer: str | None = None) -> dict:
    """Eligibility + fit for one research result. `prefer` = the category the search was for."""
    text = post_text(post)
    desc = describing_text(post)
    matches = match_categories(text, cats)
    kind, term = blocked(desc, profile)
    if kind is None:  # caption words count too, hashtags don't (they are often unrelated spam like #hurricane)
        kind, term = blocked(re.sub(r"[#@]\S+", " ", norm(post.get("caption"))), profile)
    cat = None
    if matches:
        keys = [m[0] for m in matches]
        cat = prefer if prefer in keys else keys[0]
    a = post.get("analysis") or {}
    vf, vreasons = viewer_fit(a.get("audience") if isinstance(a.get("audience"), dict) else None, cats.get(cat or "", {}), profile)
    strength = next((m[1] for m in matches if m[0] == cat), 0.0)
    brand = 0.0 if not cat else min(1.0, 0.6 + 0.15 * strength)
    eligible = bool(cat) and kind is None and vf >= 0.5
    why = []
    if cat:
        terms = next(m[2] for m in matches if m[0] == cat)
        why.append(f"matches your {cats[cat].get('label', cat)} category ({', '.join(terms[:3])})")
    else:
        why.append("does not match any of your categories")
    if kind:
        why.append(f"{kind} topic: {term}")
    why += vreasons
    return {"category": cat, "categories": [m[0] for m in matches], "brand_fit": round(brand, 3), "viewer_fit": vf,
            "eligible": eligible, "blocked": kind, "blocked_term": term, "why": why}


def assess_phrase(phrase: str, cats: dict, profile: dict, prefer: str | None = None) -> dict:
    """Eligibility for a search phrase (speculative ideas only)."""
    text = norm(phrase)
    matches = match_categories(text, cats)
    kind, term = blocked(text, profile)
    cat = None
    if matches:
        keys = [m[0] for m in matches]
        cat = prefer if prefer in keys else keys[0]
    return {"category": cat, "categories": [m[0] for m in matches], "eligible": bool(cat) and kind is None,
            "blocked": kind, "blocked_term": term,
            "brand_fit": 0.0 if not cat else 0.7, "viewer_fit": 0.6}
