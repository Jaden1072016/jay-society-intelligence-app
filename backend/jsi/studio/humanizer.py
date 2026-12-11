"""Humanizer: makes captions sound like the creator, not like AI or a brand.

Two layers:
  * rules (always available, free): strips AI tells ("Unleash", "dive into", "game-changer",
    em-dash chains, emoji walls, hashtag stuffing in the sentence), fixes stiff casing, keeps it short.
  * AI rewrite (optional): Claude via the Anthropic API when ANTHROPIC_API_KEY is set on Railway,
    with a hard monthly call cap (budget provider "anthropic", 1 unit per call). Output is labelled
    AI-suggested and the owner always chooses which version to use.
"""
from __future__ import annotations

import re

import httpx

from .. import budget
from ..config import get_settings
from ..db import session_scope
from ..logging_setup import log

AI_TELLS = [
    r"\bunleash(ing|ed)?\b", r"\bdive (deep )?into\b", r"\bdelve\b", r"\bgame[- ]changer\b", r"\belevate\b",
    r"\bin today'?s (fast[- ]paced )?(world|video)\b", r"\bembark\b", r"\bjourney\b", r"\btestament\b",
    r"\bunlock\b", r"\bseamless(ly)?\b", r"\bnext[- ]level\b", r"\bmust[- ]see\b", r"\bdon'?t miss (out|this)\b",
    r"\bwithout further ado\b", r"\bbuckle up\b", r"\bget ready to\b", r"\bjoin me as\b", r"\blet'?s go on\b",
]
MAX_CAPTION = 2200


def rules(text: str, keep_hashtags: bool = True) -> dict:
    t = (text or "").strip()
    changes = []
    for pat in AI_TELLS:
        if re.search(pat, t, re.I):
            changes.append(f"removed AI-sounding phrase /{pat.strip(chr(92) + 'b')}/")
            t = re.sub(pat, "", t, flags=re.I)
    if "—" in t:
        t = t.replace(" — ", ", ").replace("—", ", ")
        changes.append("replaced em dashes")
    emojis = re.findall(r"[\U0001F300-\U0001FAFF☀-➿]", t)
    if len(emojis) > 3:
        kept = 0

        def keep(m):
            nonlocal kept
            kept += 1
            return m.group(0) if kept <= 2 else ""
        t = re.sub(r"[\U0001F300-\U0001FAFF☀-➿]", keep, t)
        changes.append("trimmed emoji wall")
    tags = re.findall(r"#\w+", t)
    body = re.sub(r"#\w+", "", t)
    body = re.sub(r"!{2,}", "!", body)
    body = re.sub(r"\s+([,.!?])", r"\1", body)
    body = re.sub(r"(^|[.!?]\s+)([,;]\s*)", r"\1", body)
    body = re.sub(r"\s{2,}", " ", body).strip(" ,;")
    words = body.split()
    if words and sum(1 for w in words if w.isupper() and len(w) > 2) > len(words) / 2:
        body = body.capitalize()
        changes.append("toned down all caps")
    if len(body) > 150:
        cut = body[:150].rsplit(" ", 1)[0]
        body = cut.rstrip(",;") + "..."
        changes.append("shortened (first line is what people read)")
    out = (body + (" " + " ".join(dict.fromkeys(tags)) if keep_hashtags and tags else "")).strip()
    return {"text": out[:MAX_CAPTION], "changes": changes, "by": "rules", "label": "estimated"}


def ai_available() -> bool:
    return bool(get_settings().anthropic_api_key)


def _ensure_ai_budget(db):
    b = db.get(budget.Budget, "anthropic")
    if b is None:
        s = get_settings()
        b = budget.Budget(provider="anthropic", monthly_cap=s.humanizer_monthly_calls, daily_cap=max(10, s.humanizer_monthly_calls // 5),
                          per_call_max=1, enabled=True)
        db.add(b)
        db.flush()
    return b


SYSTEM = ("You rewrite TikTok captions for a young creator (@thejaysociety: gaming, streamer culture, comedy, "
          "rizz, reactions). Write like a real 20-something posting from their phone: casual, short, specific, "
          "lowercase is fine, no corporate words, no 'unleash/dive into/game-changer', no em dashes, at most two "
          "emojis, no hashtags in the sentence. Keep any facts, names and the joke. Return only the caption line.")


async def ai_rewrite(text: str, context: str = "") -> dict:
    s = get_settings()
    if not s.anthropic_api_key:
        return {"available": False, "reason": "Add ANTHROPIC_API_KEY in Railway to enable AI rewrites"}
    with session_scope() as db:
        _ensure_ai_budget(db)
        try:
            rid = budget.reserve(db, "anthropic", 1)
        except budget.BudgetRefused as e:
            return {"available": True, "error": f"Monthly AI rewrite cap reached ({e})"}
    used = 0
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post("https://api.anthropic.com/v1/messages",
                             headers={"x-api-key": s.anthropic_api_key, "anthropic-version": "2023-06-01",
                                      "content-type": "application/json"},
                             json={"model": s.humanizer_model, "max_tokens": 300, "system": SYSTEM,
                                   "messages": [{"role": "user", "content": f"Context: {context[:500]}\n\nCaption: {text[:1500]}"}]})
        used = 1
        if r.status_code != 200:
            log("humanizer", "api error", status=r.status_code)
            return {"available": True, "error": f"AI service returned {r.status_code}"}
        out = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text").strip()
        tags = re.findall(r"#\w+", text)
        final = rules(out, keep_hashtags=False)["text"]
        if tags:
            final = (final + " " + " ".join(dict.fromkeys(tags))).strip()
        return {"available": True, "text": final[:MAX_CAPTION], "by": "ai", "label": "AI-suggested", "model": s.humanizer_model}
    except httpx.HTTPError as e:
        return {"available": True, "error": f"AI service unreachable ({type(e).__name__})"}
    finally:
        with session_scope() as db:
            budget.settle(db, "anthropic", rid, 1, used, None)
