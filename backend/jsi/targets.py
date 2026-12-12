"""Specific reaction targets: the actual video to react to, picked from the research, with the opportunity and an angle.

A reaction or commentary idea is only useful when it names the clip. The target is any researched video (usually a
culture-engine clip) that is fresh, big and not itself a reaction. The proof that the *format* works still comes
from original creators; the target is only the material.
"""
from __future__ import annotations

import datetime as dt
import math
import re

KIND_WORDS = {
    "music": ("music video", "rap ", "rap video", "verse", "cypher", "freestyle", "song", "track", "album", "single"),
    "interview": ("interview", "dating show", "pop the balloon", "pop-the-balloon", "asks a", "asks two", "asks him",
                  "asks her", "street interview", "blind dat"),
    "skit": ("skit", "sketch", "parody", "comedic scene"),
    "streamer_moment": ("streamer", "livestream", "live stream", "stream ", "influencer"),
}
REACTION_WORDS = ("reacts to", "reacting to", "reaction to", "reaction video", "split-screen", "split screen",
                  "provides commentary", "live commentary", "responds to", "watches and reacts", "real-time reaction")
MAX_AGE_DAYS = 14
MIN_VIEWS = 100_000
MIN_OUTLIER = 5.0

ANGLES = {
    "interview": ("Pause after each answer and grade it A to F like a dating coach. After the last grade, answer the same "
                  "question yourself, straight to camera: that answer is the part nobody else has."),
    "skit": ("Pause on each beat and grade the joke, not the people. End with the line you would have written instead."),
    "music": ("Only the verse: your unedited face on the first bar, pause on the best and the worst bar, then a score out "
              "of 10 and who should hop on next."),
    "streamer_moment": ("You are the friend explaining what really happened: give your read in three pauses. The clip "
                        "stays under a third of the runtime; your take is the video."),
    "viral_moment": ("Three pauses, three verdicts, one final take that starts an argument in the comments."),
}
# keywords/hashtags that describe a reaction to this kind of clip (the variant's own SEO is about skits)
KIND_SEO = {
    "interview": (["street interview reaction", "dating interview reaction"], ["streetinterview", "reaction", "dating"]),
    "skit": (["skit reaction", "reacting to skits", "rating skits"], ["reaction", "skit", "reacting"]),
    "music": (["rap reaction", "first reaction", "verse reaction"], ["rapreaction", "firstlisten", "hiphop", "reaction"]),
    "streamer_moment": (["streamer reaction", "stream clip reaction"], ["reaction", "streamer"]),
    "viral_moment": (["viral clip reaction", "reacting to viral videos"], ["reaction", "viral"]),
}
WHAT = {"interview": "street interview", "skit": "skit", "music": "verse", "streamer_moment": "stream moment",
        "viral_moment": "viral clip"}


def kind_of(d: dict) -> str:
    t = f" {(d.get('concept') or '')} {(d.get('caption') or '')} ".lower()
    for k, words in KIND_WORDS.items():
        if any(w in t for w in words):
            return k
    return "viral_moment"


def is_reaction(d: dict) -> bool:
    concept, template = (d.get("concept") or "").lower(), (d.get("template") or "").lower()
    return any(w in concept for w in REACTION_WORDS) or any(w in template for w in ("reaction", "react", "commentary"))


def candidates(pool: list[dict], now: dt.datetime, used: set[str] | None = None) -> list[dict]:
    """pool: radar gather() items. Returns targets, best first."""
    used = used or set()
    out = []
    for p in pool:
        d, posted = p["d"], p.get("posted")
        if p["fit"].get("blocked") or not posted or d.get("url") in used:
            continue
        if p["c"]["engine"] == "original":
            continue  # small creators' own videos are proof, not material to roast
        age = (now - posted).days
        views, outl = d.get("views") or 0, d.get("outlier_score") or 0
        if age > MAX_AGE_DAYS or views < MIN_VIEWS or outl < MIN_OUTLIER or is_reaction(d):
            continue
        k = kind_of(d)
        score = math.log10(views) * (1 - age / (MAX_AGE_DAYS + 7)) * min(outl, 200) ** 0.25
        out.append({"kind": k, "url": d["url"], "handle": d["handle"], "views": views, "outlier_score": outl,
                    "posted_at": posted.isoformat(), "age_days": age, "concept": d.get("concept"),
                    "caption": d.get("caption"), "engine": p["c"]["engine"], "type": p["c"]["label"],
                    "category": p.get("cat"), "_score": round(score, 3)})
    out.sort(key=lambda x: -x["_score"])
    return out


def _short(n) -> str:
    if n is None:
        return "?"
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}K" if n >= 1e3 else str(int(n))


def _subject(concept: str | None) -> str:
    """'A street interview where two hosts ask a man if he would date someone with a child, ...' -> short subject."""
    c = re.sub(r"^(a|an|the)\s+", "", (concept or "").strip(), flags=re.I)
    c = re.split(r"\.\s|;|, (?:leading|while|using|which|and then)\b| leading to | while | using ", c)[0].strip(" .")
    words = c.split()
    if len(words) > 16:
        c = " ".join(words[:16]).rstrip(",") + "..."
    return c


def _short_subject(t: dict) -> str:
    """A title-sized name for the clip: 'this Pop the Balloon street interview', 'this stream moment'."""
    text = f"{t.get('concept') or ''} {t.get('caption') or ''}".lower()
    if "balloon" in text:
        return "this Pop the Balloon street interview"
    return f"this {WHAT.get(t['kind'], 'clip')} from @{t['handle']}"


def describe(t: dict) -> dict:
    """Opportunity + angle for the owner (measured numbers, estimated timing)."""
    return {
        **{k: v for k, v in t.items() if not k.startswith("_")},
        "what": WHAT.get(t["kind"], "clip"),
        "subject": _subject(t.get("concept")),
        "short": _short_subject(t),
        "opportunity": (f"Posted {t['age_days']} day(s) ago by @{t['handle']}: {_short(t['views'])} views, "
                        f"{t['outlier_score']:g}x that account's usual views. People are still watching it, so a fast, "
                        "original take can ride the same search and sound."),
        "opportunity_label": "measured (views, age); estimated (that a reaction can ride it)",
        "angle": ANGLES.get(t["kind"], ANGLES["viral_moment"]),
        "rules": [f"Credit @{t['handle']} on screen and in the caption.",
                  "Short excerpts only; your commentary must be most of the video.",
                  "Never post the clip's audio on its own; duck it under your voice."],
    }
