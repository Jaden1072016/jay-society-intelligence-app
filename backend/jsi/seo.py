"""SEO validation: every keyword and hashtag on an idea must be about that exact video.

A term is kept only if
  * it is well-formed (hashtags: 3-30 letters/digits/_; keywords: 2-6 words, no stray symbols),
  * it was not cut off (tags at the end of a caption that vidIQ truncated with "..." are dropped),
  * it is not generic filler or a known-irrelevant pattern ("best ... 2026", "ai", "apps", years),
  * it names a famous creator only when the idea itself is about that creator, and
  * most of its words appear in what the idea actually is (title, recording plan, hook, category terms).
TikTok's related searches are a source of candidates, never a reason on their own.
"""
from __future__ import annotations

import re

GENERIC_TAGS = {"fyp", "foryou", "foryoupage", "viral", "fy", "xyzbca", "xyzabc", "trending", "trend", "funny", "tiktok",
                "explore", "fypage", "fypシ", "fypシ゚", "blowthisup", "makemefamous", "viralvideo", "viraltiktok", "shorts",
                "usa", "edit", "core", "clipup", "foru", "foryourpage", "fy", "relatable", "comedy", "humor", "lol",
                "trendingreels", "millionviews", "smh", "idgaf", "haha", "wow"}
DENY_WORDS = {"ai", "best", "free", "download", "near", "me", "2024", "2025", "2026", "2027", "apk", "hack", "mod",
              "login", "website", "price", "cost", "salary", "net", "worth", "age", "wife", "girlfriend", "dead",
              "died", "arrested", "leaked", "leak", "nude", "song", "lyrics", "real", "name"}
STOP = {"a", "an", "the", "of", "to", "and", "or", "for", "with", "on", "in", "at", "my", "your", "you", "i", "me", "is",
        "it", "this", "that", "how", "what", "when", "why", "who", "do", "does", "vs", "be", "are", "was", "so", "just",
        "like", "s"}
TAG_RE = re.compile(r"^[a-z0-9_]{3,30}$")


def _stem(w: str) -> str:
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    for suf in ("ing", "ers", "er", "es", "s", "ed"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[: -len(suf)]
            break
    return w[:-1] if w.endswith("e") and len(w) > 3 else w


def vocab(*texts) -> set[str]:
    out = set()
    for t in texts:
        if isinstance(t, (list, tuple, set)):
            out |= vocab(*t)
        elif t:
            out |= {_stem(w) for w in re.findall(r"[a-z0-9]+", str(t).lower()) if w not in STOP and len(w) > 1}
    return out


def truncated_tags(caption: str | None) -> set[str]:
    """Hashtags vidIQ cut off ("#datingstor..." or "#Grandt…"): never reused."""
    return {t.lower() for t in re.findall(r"#(\w+)(?:\.\.\.|…)", caption or "")}


def caption_tags(caption: str | None) -> list[str]:
    """Complete hashtags of a caption (cut-off ones excluded)."""
    cut = truncated_tags(caption)
    return [t.lower() for t in re.findall(r"#(\w+)(?![\w.…])", caption or "") if t.lower() not in cut]


def _famous(text: str, known: list[str]) -> set[str]:
    t = " " + re.sub(r"[^a-z0-9 ]", " ", text.lower()) + " "
    tc = re.sub(r"[^a-z0-9]", "", text.lower())
    out = set()
    for n in known:
        nn = n.lower()
        compact = re.sub(r"[^a-z0-9]", "", nn)
        if f" {nn} " in t or (len(compact) >= 5 and compact in tc):
            out.add(nn)
    return out


def check_tag(tag: str, idea_vocab: set[str], idea_text: str, known: list[str], *, allow_generic=False) -> tuple[bool, str]:
    t = tag.lower().lstrip("#")
    if not TAG_RE.match(t):
        return False, "malformed"
    if t in GENERIC_TAGS and not allow_generic:
        return False, "generic"
    if re.search(r"(19|20)\d\d$", t) and t[:-4] in GENERIC_TAGS | {"best", "top"}:
        return False, "generic"
    fam = _famous(t, known)
    if fam and not fam & _famous(idea_text, known):
        return False, f"names {sorted(fam)[0]}, who this video is not about"
    if any(w in t for w in ("clips", "clip")) and not fam:
        return False, "clip-page tag"
    # relevance: the tag must be made of words the idea is about (compound tags like #datingapps count)
    if _stem(t) in idea_vocab or t in idea_vocab:
        return True, "matches the idea"
    parts = [v for v in idea_vocab if len(v) >= 3 and v in t]
    covered = sum(len(v) for v in parts)
    if parts and covered >= 0.6 * len(t):
        return True, "matches the idea"
    return False, "not about this video"


def check_keyword(kw: str, idea_vocab: set[str], idea_text: str, known: list[str]) -> tuple[bool, str]:
    k = kw.strip().lower()
    if not re.match(r"^[a-z0-9' &-]{3,60}$", k):
        return False, "malformed"
    words = [w for w in re.findall(r"[a-z0-9]+", k)]
    if not 1 <= len(words) <= 6:
        return False, "malformed"
    if any(w in DENY_WORDS for w in words):
        return False, "generic or unrelated search pattern"
    fam = _famous(k, known)
    if fam and not fam & _famous(idea_text, known):
        return False, f"names {sorted(fam)[0]}, who this video is not about"
    content = [_stem(w) for w in words if w not in STOP]
    if not content:
        return False, "no content words"
    hit = sum(1 for w in content if w in idea_vocab)
    if hit == len(content):  # every word must describe this exact video (TikTok suggestions drift: "reaction time")
        return True, "matches the idea"
    return False, "not about this video"


def clean_hashtags(candidates: list[dict], idea_text: str, idea_vocab: set[str], known: list[str],
                   truncated: set[str] = frozenset(), limit: int = 5) -> tuple[list[dict], list[dict]]:
    kept, dropped, seen = [], [], set()
    for h in candidates:
        t = h["tag"].lower().lstrip("#")
        if t in seen:
            continue
        seen.add(t)
        if t in truncated:
            dropped.append({"tag": h["tag"], "why": "cut off in the source caption"})
            continue
        if h.get("size") == "brand":
            kept.append(h)
            continue
        ok, why = check_tag(t, idea_vocab, idea_text, known)
        (kept if ok else dropped).append(h if ok else {"tag": h["tag"], "why": why})
    brand = [h for h in kept if h.get("size") == "brand"]
    rest = [h for h in kept if h.get("size") != "brand"][: max(0, limit - len(brand))]
    return rest + brand, dropped


def clean_keywords(candidates: list[str], idea_text: str, idea_vocab: set[str], known: list[str],
                   limit: int = 4) -> tuple[list[str], list[dict]]:
    kept, dropped = [], []
    for kw in candidates:
        if kw.lower() in (k.lower() for k in kept):
            continue
        ok, why = check_keyword(kw, idea_vocab, idea_text, known)
        if ok:
            kept.append(kw)
        else:
            dropped.append({"keyword": kw, "why": why})
    return kept[:limit], dropped
