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

from ..db import session_scope
from ..logging_setup import log

# (pattern, replacement): hype words get a plain word so the sentence still reads; filler gets removed.
AI_TELLS = [
    (r"\b(this|that) (game[- ]changer|must[- ]see)\b", r"\1 one"), (r"\b(an? )?game[- ]changer\b", "wild"), (r"\b(an? )?must[- ]see\b", "wild"), (r"\bnext[- ]level\b", "crazy"),
    (r"\bseamlessly\b", "smoothly"), (r"\bseamless\b", "smooth"), (r"\belevate\b", "level up"),
    (r"\b(a |an |the )?testament to\b", "proof of"), (r"\bunleash(ing|ed)?\b", ""), (r"\bdive (deep )?into\b", ""),
    (r"\bdelve( into)?\b", ""), (r"\bin today'?s (fast[- ]paced )?(world|video)\b", ""), (r"\bembark( on)?\b", ""),
    (r"\b(this|my|our|the) journey\b", r"\1 run"), (r"\bunlock\b", "get"), (r"\bdon'?t miss (out|this)\b", ""),
    (r"\bwithout further ado\b", ""), (r"\bbuckle up\b", ""), (r"\bget ready to\b", ""), (r"\bjoin me as\b", ""),
    (r"\blet'?s go on\b", ""),
]
MAX_CAPTION = 2200


def rules(text: str, keep_hashtags: bool = True) -> dict:
    t = (text or "").strip()
    changes = []
    for pat, repl in AI_TELLS:
        if re.search(pat, t, re.I):
            changes.append(f"{'replaced' if repl else 'removed'} AI-sounding phrase /{pat.replace(chr(92) + 'b', '')}/")
            t = re.sub(pat, repl, t, flags=re.I)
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
    body = re.sub(r"\b(a|an|the|to|and|of)\s*([,.!?]|$)", r"\2", body, flags=re.I).strip(" ,;")
    body = re.sub(r"\s+([,.!?])", r"\1", body)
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
    """Same switch as the rest of the AI layer: API key on Railway AND ai_engine.enabled."""
    from .. import ai
    with session_scope() as db:
        return ai.available(db)[0]


SYSTEM = ("You rewrite TikTok captions for a young creator (@thejaysociety: gaming, streamer culture, comedy, "
          "rizz, reactions). Write like a real 20-something posting from their phone: casual, short, specific, "
          "lowercase is fine, no corporate words, no 'unleash/dive into/game-changer', no em dashes, at most two "
          "emojis, no hashtags in the sentence. Keep any facts, names and the joke. Put the main search keyword "
          "early if the context gives one. Give two options: one plain, one with a stronger hook.")
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["captions"],
          "properties": {"captions": {"type": "array", "minItems": 1, "maxItems": 2,
                                      "items": {"type": "string", "maxLength": 300}}}}


async def ai_rewrite(text: str, context: str = "") -> dict:
    """AI caption rewrite through the shared AI layer (one model, one dollar budget). Labelled AI-suggested;
    the owner always picks the version. Rules run over the output as a final safety net."""
    from .. import ai
    with session_scope() as db:
        ok, why = ai.available(db)
        model = ai.config(db)["model"]
    if not ok:
        return {"available": False, "reason": f"AI rewrites are off: {why}"}
    r = await ai.call_json(session_scope, "caption", SYSTEM, {"context": context[:500], "caption": text[:1500]},
                           SCHEMA, model=model, max_tokens=600, effort="low", est_input_tokens=500)
    if not r["ok"]:
        return {"available": True, "error": r["error"]}
    tags = list(dict.fromkeys(re.findall(r"#\w+", text)))
    options = []
    for c in r["data"].get("captions") or []:
        final = rules(c, keep_hashtags=False)["text"]
        options.append(((final + " " + " ".join(tags)).strip())[:MAX_CAPTION])
    if not options:
        return {"available": True, "error": "AI returned no caption"}
    return {"available": True, "text": options[0], "options": options, "by": "ai", "label": "AI-suggested",
            "model": model, "usd": r.get("usd")}
