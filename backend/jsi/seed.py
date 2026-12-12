"""Owner defaults: audience profile, content categories, watchlist seed (unverified until checked)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Creator, Setting

PROFILE_VERSION = 3
AUDIENCE_PROFILE = {
    "version": PROFILE_VERSION,
    "brand": "Jay Society: personality-driven entertainment. Streaming culture, comedy and conversations, "
             "not exclusively a gaming channel.",
    "country": "US",
    "language": "en",
    "age_range": [18, 29],
    "interests": ["streamer culture", "comedy", "gaming entertainment", "hip-hop", "R&B", "dating humor", "reactions",
                  "personality-driven entertainment", "entertaining conversations"],
    # How the ideal viewer is known. vidIQ's per-video audience notes ("Gen Z, US") are an inference about who a video
    # reaches, not measured demographics; JSI shows them as "inferred" and never as proof.
    "viewer_basis": "owner-defined",
    "growth_goal": "new_audience",  # optimise for reaching new viewers, not only current followers
    # Topics that are off-brand for this audience. A research result whose description matches one is never recommended.
    "exclude_terms": ["children", "kids", "toddler", "baby", "nail", "makeup", "skincare", "real estate",
                      "stock market", "crypto", "forex", "weather", "hurricane", "politics", "election", "church sermon",
                      "monkeys and humans", "animal", "pets", "recipe", "knitting", "anime edit", "day trading",
                      "daytrading", "trading", "trades"],
    # Sensitive phrasing the radar should not turn into an idea on its own (owner can edit).
    "sensitive_terms": ["black people", "white people", "race", "racist", "religion", "gay", "trans", "immigrant", "rip", "died",
                        "death", "shooting", "killed in"],
    "note": "Owner-defined target. Measured follower audience differs; both are shown side by side.",
    # Famous creators the audience follows. A video that is mostly about one of them, posted by someone else, counts as
    # culture/trend intelligence, not as proof that a small creator's original format works.
    "known_creators": ["kai cenat", "ishowspeed", "lacy", "n3on", "fousey", "flightreacts", "caseoh", "jynxzi", "ddg",
                       "plaqueboymax", "cuffem", "jshock", "silky", "adapt", "marlon", "stable ronaldo", "duke dennis",
                       "rakai", "agent00", "yourrage", "myron gaines", "zoe spencer", "ahna mac", "fanum", "deshae frost",
                       "jasontheween", "adin ross", "xqc", "druski", "nevaeh", "sneako", "raud", "ray"],
    "content_preferences": {
        "max_ideas": 5,            # fewer, better ideas: the radar never pads the list
        "max_gaming_ideas": 1,     # GTA + stream-highlight ideas combined, so gaming never dominates Today
        "min_originality": 0.6,    # an idea needs original-creator proof, not reposted clips
        "min_score": 70,
    },
}

CATEGORIES_VERSION = 3
# Starting research weights (share of research effort, not a posting quota). Owner-editable.
RESEARCH_WEIGHTS = {"videochat": 15, "rizz": 15, "reactions": 15, "relatable": 10, "interviews": 10, "talking": 10,
                    "dance": 8, "gta": 7, "streaming": 5, "lifestyle": 5}
LABEL_UPDATES = {"reactions": ("Reactions", "Reactions & commentary"), "streaming": ("Stream highlights", "Original stream highlights")}


def _cat(label, query, audience, include, seeds, *, weak=(), needs_text=True, needs_speech=True, priority=2, feasibility=0.7):
    return {"label": label, "research_query": query, "audience": audience, "include_terms": list(include),
            "weak_terms": list(weak), "seeds": list(seeds), "needs_text": needs_text, "needs_speech": needs_speech,
            "priority": priority, "feasibility": feasibility, "enabled": True, "research_weight": 5}


# key -> label, targeted research query, category-specific audience (they are not all identical), match terms
# (a result must match at least one include term to count), TikTok search seeds and hashtag seeds.
CATEGORIES = {
    "videochat": _cat(
        "Monkey / Omegle-style interactions",
        "Funny random video chat interactions with strangers on Monkey app, Omegle, Umingle or OmeTV: rizz, roasting, "
        "singing, reactions, split-screen",
        {"ages": [16, 25], "gender": "mixed", "interests": ["streamer culture", "comedy", "rizz"]},
        ["video chat", "omegle", "monkey app", "umingle", "ometv", "ome tv", "random chat", "chatroulette", "strangers online",
         "stranger on", "with strangers", "facetime"],
        ["monkey app", "omegle", "umingle"], priority=1, feasibility=0.8),
    "interviews": _cat(
        "Interviews & entertaining conversations",
        "Entertaining street interviews and conversations with strangers or guests: funny questions, unexpected answers, "
        "hot seat questions, podcast-style clips",
        {"ages": [18, 30], "gender": "mixed", "interests": ["comedy", "conversations", "culture"]},
        ["interview", "asking strangers", "asks strangers", "asking people", "street", "podcast", "conversation", "hot seat",
         "q&a", "questions"],
        ["street interview", "asking strangers"], priority=1, feasibility=0.6),
    "rizz": _cat(
        "Dating & rizz comedy",
        "Dating and rizz comedy: pickup lines, shooting your shot, flirting, date reactions, funny relationship moments",
        {"ages": [18, 27], "gender": "mixed", "interests": ["dating humor", "comedy"]},
        ["rizz", "flirt", "dating", "pickup line", "pick up line", "shoot my shot", "shooting his shot", "girlfriend",
         "boyfriend", "crush", "relationship", "first date", "asking her out", "date", "situationship", "talking stage"],
        ["rizz", "dating"], priority=1, feasibility=0.6),
    "reactions": _cat(
        "Reactions & commentary",
        "Creator reacting on camera to viral clips, music drops or streamer moments: split-screen reaction with funny commentary",
        {"ages": [16, 28], "gender": "mostly male", "interests": ["hip-hop", "streamer culture", "comedy"]},
        ["react", "reaction", "reacting", "reacts", "responds to", "watching"],
        ["reacting to", "reaction"], needs_text=False, priority=1, feasibility=0.9),
    "talking": _cat(
        "Talking & storytelling",
        "Talking-to-camera storytime and opinion videos: funny personal stories, hot takes and rants told directly to camera",
        {"ages": [18, 30], "gender": "mixed", "interests": ["storytelling", "comedy", "opinions"]},
        ["storytime", "story time", "tells a story", "telling a story", "talking to camera", "talking head", "talks to the camera",
         "hot take", "opinion", "rant", "explains"],
        ["storytime", "hot take"], priority=2, feasibility=0.85),
    "relatable": _cat(
        "Relatable comedy",
        "Relatable comedy skits about everyday young adult life: POV skits, when-you situations, friends, school, work and "
        "family humor",
        {"ages": [18, 30], "gender": "mixed", "interests": ["comedy", "skits", "memes"]},
        ["relatable", "pov", "skit", "sketch", "be like", "when you", "every time", "parody", "acting out"],
        ["relatable", "pov"], weak=["funny", "comedy", "humor", "humorous", "comedic"], priority=2, feasibility=0.7),
    "dance": _cat(
        "Dancing & trending sounds",
        "Dance trends to trending hip-hop and R&B sounds: dance challenges, freestyle dancing, choreography, lip sync",
        {"ages": [16, 25], "gender": "mixed", "interests": ["hip-hop", "R&B", "dance trends"]},
        ["dance", "dancing", "choreo", "choreography", "dance challenge", "freestyle", "lip sync", "lip-sync", "two step"],
        ["dance trend", "new dance"], needs_text=False, needs_speech=False, priority=2, feasibility=0.5),
    "gta": _cat(
        "GTA RP & gaming entertainment",
        "Funny GTA 5 roleplay (GTA RP / FiveM) and GTA 6 moments: chaotic voice-chat interactions, trolling, police chases "
        "with comedic dialogue, streamer reactions to gameplay",
        {"ages": [16, 29], "gender": "mostly male", "interests": ["gaming", "streamer culture", "comedy"]},
        ["gta", "grand theft auto", "roleplay", "fivem", "los santos", "vice city", "leonida", "gameplay", "video game"],
        ["gta rp", "gta 6"], needs_text=False, priority=1, feasibility=0.9),
    "streaming": _cat(
        "Original stream highlights",
        "Small streamers posting clips of their own livestreams: funny moments with chat, IRL stream moments, "
        "reactions on their own stream",
        {"ages": [16, 27], "gender": "mostly male", "interests": ["Kick", "Twitch", "streamer culture"]},
        ["stream", "streamer", "livestream", "kick", "twitch", "irl stream", "kai cenat", "ishowspeed", "lacy", "ddg",
         "jasontheween", "plaqueboymax", "duke dennis", "fanum", "flight"],
        ["streamer clips", "kai cenat"], needs_text=False, priority=1, feasibility=0.9),
    "lifestyle": _cat(
        "Lifestyle & personality",
        "Personality-driven lifestyle videos from young men: day in my life, gym, outfits, apartment, behind the scenes with "
        "friends",
        {"ages": [18, 29], "gender": "mixed", "interests": ["fashion", "fitness", "hip-hop", "personality"]},
        ["day in my life", "vlog", "gym", "workout", "outfit", "fit check", "apartment", "routine", "lifestyle",
         "behind the scenes"],
        ["day in my life", "fit check"], needs_text=False, needs_speech=False, priority=3, feasibility=0.6),
}

for _k, _w in RESEARCH_WEIGHTS.items():
    CATEGORIES[_k]["research_weight"] = _w

# Handles stay unverified until a provider confirms them. Setup check 2026-12-11 (vidIQ): kaicenat,
# ishowspeed, jasontheween, lacy confirmed; DDG's TikTok is @pontiacmadeddg (not @ddg).
WATCHLIST_SEED = [
    ("kaicenat", "Kai Cenat"), ("pontiacmadeddg", "DDG"), ("deshaefrost", "Deshae Frost"), ("plaqueboymax", "PlaqueBoyMax"),
    ("dukedennis", "Duke Dennis"), ("fanum", "Fanum"), ("ishowspeed", "IShowSpeed"), ("raud", "Raud"),
    ("lacy", "Lacy"), ("stableronaldo", "Stable Ronaldo"), ("jasontheween", "JasonTheWeen"),
    ("marlon", "Marlon"), ("rakai", "Rakai"),
]

SETUP_VERIFIED = {  # handle -> followers seen in the 2026-12-11 setup check
    "kaicenat": 25_500_000, "ishowspeed": 57_500_000, "jasontheween": 1_700_000, "lacy": 5_900_000,
    "pontiacmadeddg": 7_300_000,
}
HANDLE_CORRECTIONS = {"ddg": "pontiacmadeddg"}
# tried automatically if the primary handle is not found
ALTERNATES = {"rakai": ["2xrakai"], "ddg": ["pontiacmadeddg"]}

DEFAULTS = {
    "audience_profile": AUDIENCE_PROFILE,
    "categories": {"_version": CATEGORIES_VERSION, **CATEGORIES},
    "posting_slots_et": ["16:00", "19:00"],
    "vidiq_plan": {},
    "radar_hour_et": 7,
}


def _upgrade(db: Session, key: str, version_field: str, version: int, default) -> bool:
    """Replace a stored v1 setting with the v2 default once, keeping the old value as a backup."""
    row = db.get(Setting, key)
    if row is None or not isinstance(row.value, dict):
        return False
    stored_v = row.value.get(version_field) if key == "audience_profile" else row.value.get("_version")
    if stored_v is not None and stored_v >= version:
        return False
    if db.get(Setting, f"{key}_v1_backup") is None:
        db.add(Setting(key=f"{key}_v1_backup", value=row.value))
    row.value = default
    return True


V2_INTERESTS = ["streaming culture", "comedy", "gaming", "hip-hop", "R&B", "entertaining conversations", "reactions",
                "relatable personality-driven content"]
OLD_STREAMING_QUERY = ("Funny livestream highlights and streamer clips: Kick and Twitch streamers' viral moments, IRL streams, "
                       "chat reactions, collabs")


def _merge_v3(db: Session) -> list[str]:
    """v2 -> v3 without losing owner edits: add new keys, and change a value only if it is still the old default."""
    done = []
    row = db.get(Setting, "audience_profile")
    if row is not None and isinstance(row.value, dict) and (row.value.get("version") or 0) < 3:
        v = dict(row.value)
        if v.get("interests") == V2_INTERESTS:
            v["interests"] = AUDIENCE_PROFILE["interests"]
        ex = list(v.get("exclude_terms") or [])
        v["exclude_terms"] = ex + [t for t in ("day trading", "daytrading", "trading", "trades") if t not in ex]
        for k in ("known_creators", "content_preferences", "viewer_basis"):
            v.setdefault(k, AUDIENCE_PROFILE[k])
        v["version"] = 3
        row.value = v
        done.append("audience_profile")
    row = db.get(Setting, "categories")
    if row is not None and isinstance(row.value, dict) and (row.value.get("_version") or 0) < 3:
        v = {k: (dict(x) if isinstance(x, dict) else x) for k, x in row.value.items()}
        for k, c in v.items():
            if k.startswith("_") or not isinstance(c, dict):
                continue
            c.setdefault("research_weight", RESEARCH_WEIGHTS.get(k, 5))
            if k == "rizz":
                c["include_terms"] = list(c.get("include_terms") or []) + [
                    t for t in ("date", "situationship", "talking stage") if t not in (c.get("include_terms") or [])]
            if k in LABEL_UPDATES and c.get("label") == LABEL_UPDATES[k][0]:
                c["label"] = LABEL_UPDATES[k][1]
            if k == "streaming" and c.get("research_query") == OLD_STREAMING_QUERY:
                c["research_query"] = CATEGORIES["streaming"]["research_query"]
        v["_version"] = 3
        row.value = v
        done.append("categories")
    return done


def run(db: Session) -> dict:
    added = {"settings": 0, "creators": 0, "upgraded": []}
    for k, v in DEFAULTS.items():
        if db.get(Setting, k) is None:
            db.add(Setting(key=k, value=v))
            added["settings"] += 1
    db.flush()
    if _upgrade(db, "audience_profile", "version", 2, AUDIENCE_PROFILE):
        added["upgraded"].append("audience_profile")
    if _upgrade(db, "categories", "_version", 2, {"_version": CATEGORIES_VERSION, **CATEGORIES}):
        added["upgraded"].append("categories")
    added["upgraded"] += _merge_v3(db)
    import datetime as dt
    check = dt.datetime(2026, 12, 11, 14, 0, tzinfo=dt.timezone.utc)
    for old, new in HANDLE_CORRECTIONS.items():
        row = db.scalar(select(Creator).where(Creator.handle == old, Creator.source == "seed"))
        if row is not None and not db.scalar(select(Creator.id).where(Creator.handle == new)):
            row.handle, row.handle_status = new, "unverified"
            row.notes = ((row.notes or "") + f"\nhandle corrected @{old} -> @{new} (setup check)").strip()
    existing = set(db.scalars(select(Creator.handle)))
    for handle, label in WATCHLIST_SEED:
        if handle not in existing:
            db.add(Creator(handle=handle, label=label, role="inspiration", source="seed", verified=False))
            added["creators"] += 1
    db.flush()
    for c in db.scalars(select(Creator).where(Creator.handle.in_(list(SETUP_VERIFIED)), Creator.handle_status == "unverified")):
        c.handle_status, c.verified, c.verified_at, c.handle_checked_at = "verified", True, check, check
        c.followers, c.followers_at = SETUP_VERIFIED[c.handle], check
        c.notes = ((c.notes or "") + "\n2026-12-11: confirmed via vidIQ during setup").strip()
    db.flush()
    from . import influencers
    added["influencer_rows_imported"] = influencers.import_saved(db)
    added["inspiration_test_queued"] = queue_inspiration_test(db)
    return added


# The owner asked for one real inspiration analysis "when credits permit". It is queued once (10 vidIQ credits) and
# runs automatically after every category has been researched and the day's allowance has 10 spare credits.
INSPIRATION_TEST_URL = "https://www.tiktok.com/@balloonclips2025/video/7716184226705509662"


def queue_inspiration_test(db: Session) -> int:
    from .models import InspirationAnalysis
    flag = db.get(Setting, "_inspiration_test_queued")
    if flag is not None:
        return 0
    db.add(InspirationAnalysis(url=INSPIRATION_TEST_URL, video_id="7716184226705509662", handle="balloonclips2025",
                               status="queued", queued_by="system"))
    db.add(Setting(key="_inspiration_test_queued", value=True))
    db.flush()
    return 1


def set_setting(db: Session, key: str, value) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value
    db.flush()


def get_setting(db: Session, key: str):
    row = db.get(Setting, key)
    return row.value if row is not None else DEFAULTS.get(key)


def categories(db: Session, *, include_disabled: bool = False) -> dict:
    """Owner categories without internal keys; disabled ones are skipped unless asked for."""
    raw = get_setting(db, "categories") or {}
    return {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)
            and (include_disabled or v.get("enabled", True))}


def profile(db: Session) -> dict:
    p = {**AUDIENCE_PROFILE, **(get_setting(db, "audience_profile") or {})}
    p["content_preferences"] = {**AUDIENCE_PROFILE["content_preferences"], **(p.get("content_preferences") or {})}
    return p
