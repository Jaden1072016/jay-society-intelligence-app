"""Who made this video, and is it their own work?  (Research Intelligence V4)

Every research result is put into one content type and one research engine:

  original creator discovery (primary evidence for ideas)
    original_personality   talking head, storytime, monologue, POV/skit by the account itself
    original_commentary    the creator reacts on camera and adds real commentary (transformative)
    original_gameplay      the creator's own gameplay with their own commentary / reaction
    original_performance   dancing or performing on camera
    original_interaction   interviews, strangers, video chat, social interactions the creator runs
  cultural & trend intelligence (what the audience talks about; never primary evidence)
    repost_influencer_clip a famous creator's stream or video clipped by someone else
    music_edit             the music carries the video; no one speaks
    faceless_compilation   montage / top-5 / compilation without a recognisable creator
    low_effort_repost      TV/cartoon/show footage or mobile-game filler
  uncertain               not enough signal either way: shown, never used as proof
Watchlist creators' own videos go to the third engine, influencer intelligence.

The decision uses vidIQ's description of the video (concept, format, hook, audio), the caption, hashtags and
@mentions, and the account's size. A username alone never makes a video a repost: a "clips"-style handle adds
only a small signal that must be backed by the content itself.
"""
from __future__ import annotations

import re
from functools import lru_cache

ORIGINAL_TYPES = ("original_personality", "original_commentary", "original_gameplay", "original_performance",
                  "original_interaction")
CULTURE_TYPES = ("repost_influencer_clip", "music_edit", "faceless_compilation", "low_effort_repost")
LABELS = {
    "original_personality": "Original: personality / talking",
    "original_commentary": "Original: commentary / transformative reaction",
    "original_gameplay": "Original: own gameplay with commentary",
    "original_performance": "Original: dance / performance",
    "original_interaction": "Original: interviews / social interaction",
    "repost_influencer_clip": "Reposted influencer clip",
    "music_edit": "Music-driven edit",
    "faceless_compilation": "Faceless compilation",
    "low_effort_repost": "Low-effort repost",
    "uncertain": "Uncertain ownership",
    "influencer": "Watchlist influencer",
}
ENGINE = {**{t: "original" for t in ORIGINAL_TYPES}, **{t: "culture" for t in CULTURE_TYPES},
          "uncertain": "uncertain", "influencer": "influencer"}

# Famous creators the audience follows. Editable by the owner (audience profile -> known_creators); the watchlist is
# always added. Names that are also ordinary words only count as a #hashtag or @mention.
KNOWN_CREATORS = [
    "kai cenat", "kaicenat", "ishowspeed", "lacy", "n3on", "fousey", "flightreacts", "caseoh", "jynxzi", "hivise",
    "ddg", "pontiacmadeddg", "plaqueboymax", "cuffem", "jshock", "j-shock", "silky", "adapt", "marlon", "stable ronaldo",
    "stableronaldo", "duke dennis", "dukedennis", "rakai", "2xrakai", "agent00", "yourrage", "myron gaines",
    "myrongaines", "clix", "zoe spencer", "zoespencer", "ahna mac", "ahnamac", "ray", "fanum", "deshae frost",
    "deshaefrost", "jasontheween", "adin ross", "adinross", "xqc", "sketch", "druski", "nevaeh", "sneako", "raud",
    "flight", "speed", "dlou", "summyah", "reggie", "jaycinco", "peanuts", "droid", "puffer", "reece",
]
AMBIGUOUS = {"ray", "flight", "speed", "adapt", "silky", "sketch", "peanuts", "droid", "puffer", "reece", "reggie", "clix",
             "marlon", "raud"}

SHOWS = ("south park", "rick and morty", "rick & morty", "family guy", "spongebob", "simpsons", "cartoon", "animated clip",
         "television show", "tv show", "pop the balloon", "poptheballoon", "dating show", "blind dating show",
         "mobile game", "subway surfers", "minecraft parkour", "anime clip")
COMPILATION = ("compilation", "montage", "highlight reel", "top 5", "top five", "top-5", "ranked", "countdown",
               "best moments", "funniest moments", "rapid-fire")
REPOST_PHRASES = ("a popular streamer", "popular streamer", "a clip from", "clip from an", "livestream clip",
                  "stream capture", "screen recording of", "captured and reposted", "reposted", "streamer highlight",
                  "highlights clip", "stream highlight", "streamer clip", "from a live stream", "influencer livestream",
                  "during a live stream", "on a live stream", "from his stream", "from her stream")
ORIGINAL_STYLES = ("talking head", "skit", "monologue", "on-camera", "on camera", "selfie", "pov", "handheld",
                   "storytelling", "self-dialogue", "presentation", "stitch", "car chat", "anecdote", "lip sync",
                   "street interview", "man on the street", "man-on-the-street")
ORIGINAL_VERBS = ("creator shares", "creator tells", "creator jokes", "creator performs", "creator speaks", "creator critiques",
                  "creator provides", "creator calls out", "creator explains", "creator rates", "creator asks",
                  "creator interviews", "creator records", "young man performs", "woman laughs", "man performs",
                  "critiques", "tells a humorous", "performs both sides", "skit about", "jokes about", "two men react")
REFLEXIVE = ("herself", "himself", "themselves", "his own", "her own", "their own", "of themselves")
SPEECH = ("speak", "speech", "talk", "voice", "comment", "narrat", "dialogue", "story", "conversation", "says", "asks",
          "exclaims", "laugh", "yell", "shout")
MUSIC_FIRST = ("song", "music", "beat", "track", "instrumental", "remix")
INTERACTION = ("interview", "stranger", "video chat", "omegle", "monkey app", "asks people", "asking people", "public interaction",
               "man on the street", "man-on-the-street", "prank", "approach")
GAMEPLAY = ("gameplay", "video game", "grand theft auto", "gta", "roleplay", "fivem", "in-game", "game footage")
COMMENTARY = ("react", "commentary", "critique", "reaction", "stitch", "responds")
PERFORMANCE = ("dance", "dancing", "choreograph", "freestyle rap", "singing")
CLIP_HANDLE = re.compile(r"(clip|c1ip|clipz|clipp|edits?$|daily|hub|\.tv$|tv$|reels|moments|highlights|repost|fanpage|core$)")


@lru_cache(maxsize=2048)
def _rx(term: str) -> re.Pattern:
    return re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?:'?s|es)?(?![a-z0-9])")


def _any(text: str, terms) -> list[str]:
    return [t for t in terms if _rx(t).search(text)]


def _sub(text: str, terms) -> list[str]:
    return [t for t in terms if t in text]


def _parts(post: dict) -> dict:
    a = post.get("analysis") or {}
    g = lambda k: a.get(k) if isinstance(a.get(k), dict) else {}  # noqa: E731
    fmt, hook, audio = g("format"), g("hook_0_3s"), g("audio")
    cap = post.get("caption") or ""
    return {
        "concept": (a.get("concept") or "").lower(),
        "style": f"{fmt.get('template') or ''} {fmt.get('style') or ''}".lower(),
        "hook_audio": (hook.get("audio") or "").lower(),
        "hook_visual": (hook.get("visual") or "").lower(),
        "mix": (audio.get("audio_mix") or "").lower(),
        "caption_text": re.sub(r"[#@]\S+", " ", cap).lower(),
        "tags": [t.lower() for t in re.findall(r"#([\w.]+)", cap)],
        "mentions": [m.lower() for m in re.findall(r"@([\w.]+(?: [A-Z][\w.]+)?)", cap)],
        "handle": (post.get("handle") or "").lower(),
    }


def famous_in(post: dict, known: list[str] | None = None) -> dict:
    """Famous creators named in the caption text, hashtags/mentions, or vidIQ's description."""
    p = _parts(post)
    names = [n.lower() for n in (known or KNOWN_CREATORS)]
    compact = lambda s: re.sub(r"[^a-z0-9]", "", s)  # noqa: E731
    tags = {compact(t) for t in p["tags"]} | {compact(m) for m in p["mentions"]}
    in_tags = sorted({n for n in names if any(t == compact(n) or (t.startswith(compact(n)) and len(compact(n)) >= 5)
                                              for t in tags)})
    safe = [n for n in names if n not in AMBIGUOUS]
    in_caption = sorted(set(_any(p["caption_text"], safe)))
    in_concept = sorted(set(_any(p["concept"], safe)))
    fan_tag = [t for t in p["tags"] if t.endswith(("clips", "clip", "memes", "core", "edits", "moments"))
               and any(t.startswith(compact(n)) for n in names if len(compact(n)) >= 4)]
    return {"caption": in_caption, "tags": in_tags, "concept": in_concept, "fan_tags": fan_tag,
            "all": sorted(set(in_caption) | set(in_tags) | set(in_concept))}


def classify(post: dict, known: list[str] | None = None, watchlist: set[str] | frozenset = frozenset()) -> dict:
    """Content type + engine for one research result, with the signals that decided it."""
    p = _parts(post)
    if p["handle"] in {w.lower() for w in watchlist}:
        return {"type": "influencer", "engine": "influencer", "label": LABELS["influencer"], "original": None,
                "repost": None, "signals": ["watchlist creator's own account"], "famous": []}
    fam = famous_in(post, known)
    sig: list[str] = []
    rep = orig = 0.0
    desc = f"{p['concept']} {p['style']}"
    # --- repost signals
    if fam["caption"]:
        rep += 1.5
        sig.append(f"caption is about {', '.join(fam['caption'][:2])}")
    if fam["tags"]:
        rep += 1.0
        sig.append(f"tags/mentions {', '.join(fam['tags'][:3])}")
    if fam["concept"]:
        rep += 1.0
        sig.append(f"video description names {', '.join(fam['concept'][:2])}")
    if fam["fan_tags"]:
        rep += 0.5
        sig.append(f"fan-clip hashtag #{fam['fan_tags'][0]}")
    rp = _sub(desc, REPOST_PHRASES)
    if rp:
        rep += 1.5
        sig.append(f"described as '{rp[0]}'")
    if re.match(r"^(a|the) (popular |live|twitch |kick )?streamer\b", p["concept"]):
        rep += 1.0 if fam["tags"] else 0.5
        sig.append("subject is 'a streamer'" + (" and the tags name who" if fam["tags"] else " (often a clip of someone else)"))
    if CLIP_HANDLE.search(p["handle"]):
        rep += 0.5
        sig.append("clip-style username (weak signal on its own)")
    # --- original signals
    own = re.sub(r"[^a-z0-9]", "", p["handle"])
    if own and any(re.sub(r"[^a-z0-9]", "", t) == own for t in p["tags"]):
        orig += 1.5
        sig.append("tags its own name (#%s)" % own)
    st = _sub(p["style"], ORIGINAL_STYLES)
    if st:
        orig += 2.0
        sig.append(f"format: {st[0]}")
    vb = _sub(p["concept"], ORIGINAL_VERBS)
    if vb:
        orig += 1.0
        sig.append(f"'{vb[0]}'")
    rf = _any(p["concept"], REFLEXIVE)
    if rf:
        orig += 2.0
        sig.append(f"the creator's own footage ('{rf[0]}')")
    speaks = bool(_sub(p["hook_audio"], SPEECH))
    if speaks and ("creator" in p["hook_audio"] or "immediate" in p["hook_audio"]) and not fam["all"]:
        orig += 0.5
    if not fam["all"] and "commentary" in p["concept"] and "creator" in p["concept"]:
        orig += 0.5
        sig.append("the creator adds commentary")
    if not fam["all"]:
        orig += 1.0
        sig.append("no famous creator named")
    if "looking directly into" in p["hook_visual"] or "directly to the camera" in p["hook_visual"] \
            or "into the lens" in p["hook_visual"] or "into the camera" in p["hook_visual"]:
        orig += 0.5
        sig.append("speaks straight to camera")
    # --- decision
    def out(t: str) -> dict:
        return {"type": t, "engine": ENGINE[t], "label": LABELS[t], "original": round(orig, 2), "repost": round(rep, 2),
                "signals": sig[:6], "famous": fam["all"]}

    music_first = bool(_sub(p["hook_audio"], MUSIC_FIRST)) and not speaks
    on_camera_self = bool(st) and not fam["all"]
    if _sub(p["style"], PERFORMANCE) and not fam["all"] or (
            re.match(r"^(a|the) (young )?(creator|man|woman|girl|guy) (dances|performs a dance)", p["concept"])):
        return out("original_performance")
    if _sub(desc + " " + " ".join(p["tags"]), SHOWS):
        sig.append("TV / show / mobile-game footage")
        return out("low_effort_repost")
    if _sub(desc, COMPILATION):
        sig.append("compilation / montage")
        return out("repost_influencer_clip" if fam["all"] else "faceless_compilation")
    if rep >= 2.0 and rep >= orig:
        return out("repost_influencer_clip")
    if (p["mix"] == "music only" or music_first) and not on_camera_self and "commentary" not in p["concept"]:
        sig.append("the music carries it; nobody talks")
        return out("music_edit")
    if orig >= 2.5 and orig - rep >= 1.5:
        text = f"{desc} {p['hook_visual']}"
        if _sub(text, INTERACTION):
            return out("original_interaction")
        if _sub(text, GAMEPLAY):
            return out("original_gameplay")
        if _sub(p["concept"], COMMENTARY) and not st:
            return out("original_commentary")
        return out("original_personality")
    return out("uncertain")


def originality(t: str) -> float | None:
    return {"original_personality": 1.0, "original_interaction": 1.0, "original_performance": 0.95,
            "original_commentary": 0.85, "original_gameplay": 0.85, "uncertain": 0.4, "influencer": 0.9,
            "repost_influencer_clip": 0.1, "music_edit": 0.2, "faceless_compilation": 0.1, "low_effort_repost": 0.0}.get(t)


def personality(t: str, category: str | None) -> float | None:
    """How much the video sells the creator's personality. Judged per category: a dance performance is not marked
    down for having no talking, and gameplay counts only as far as the creator's own voice carries it."""
    base = {"original_personality": 0.95, "original_interaction": 0.9, "original_commentary": 0.85,
            "original_performance": 0.85, "original_gameplay": 0.7, "uncertain": 0.4, "influencer": 0.9,
            "repost_influencer_clip": 0.2, "music_edit": 0.15, "faceless_compilation": 0.05, "low_effort_repost": 0.05}.get(t)
    if base is None:
        return None
    if category == "dance" and t == "original_performance":
        return 0.9
    return base


def merge_ai(c: dict, read: dict | None) -> dict:
    """Combine the rules' decision with a stored AI read (deterministic given both).

    * watchlist creators stay "influencer";
    * rules unsure, AI sure (high/medium)  -> AI type;
    * they disagree and the AI is highly confident it is NOT original -> AI type (protects the proof bar);
    * they disagree and the AI is highly confident it IS original -> AI type only when no famous creator is involved;
    * otherwise the rules stand. The outcome and who decided are recorded."""
    if not read or c.get("type") == "influencer" or read.get("type") not in ENGINE:
        return c
    t_rules, t_ai, conf = c["type"], read["type"], read.get("confidence")
    out = dict(c)
    out["ai"] = {k: read.get(k) for k in ("type", "humor", "mechanism", "context", "viewer_fit", "confidence")}
    decided = "rules"
    if t_ai == t_rules:
        decided = "rules + AI agree"
    elif t_rules == "uncertain" and t_ai != "uncertain" and conf in ("high", "medium"):
        decided = "AI"
    elif conf == "high" and ENGINE[t_ai] != "original" and ENGINE[t_rules] == "original":
        decided = "AI"
    elif conf == "high" and ENGINE[t_ai] == "original" and ENGINE[t_rules] != "original" and not c.get("famous"):
        decided = "AI"
    if decided == "AI":
        out.update({"type": t_ai, "engine": ENGINE[t_ai], "label": LABELS[t_ai]})
        out["signals"] = list(c.get("signals") or []) + [f"AI read: {read.get('humor') or t_ai} ({conf} confidence)"]
    out["decided_by"] = decided
    out["rules_type"] = t_rules
    return out
