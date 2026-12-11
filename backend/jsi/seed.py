"""Owner defaults: audience profile, content categories, watchlist seed (unverified until checked)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Creator, Setting

AUDIENCE_PROFILE = {
    "country": "US",
    "language": "en",
    "age_range": [18, 29],
    "interests": ["gaming", "comedy", "hip-hop/R&B", "streamer culture"],
    "note": "Owner-defined target. Measured follower audience differs; both are shown side by side.",
}

# key -> label, seed queries used for related searches and hashtag suggestions
CATEGORIES = {
    "interviews": {"label": "Monkey/Omegle-style interviews", "seeds": ["omegle", "monkey app", "street interview"],
                   "needs_text": True, "needs_speech": True},
    "rizz": {"label": "Rizz / dating comedy", "seeds": ["rizz", "dating comedy"], "needs_text": True, "needs_speech": True},
    "reactions": {"label": "Reactions", "seeds": ["reaction", "reacting to"], "needs_text": False, "needs_speech": True},
    "talking": {"label": "Talking / opinions", "seeds": ["hot take", "storytime"], "needs_text": True, "needs_speech": True},
    "dance": {"label": "Dancing / music", "seeds": ["dance trend", "new dance"], "needs_text": False, "needs_speech": False},
    "gta": {"label": "GTA RP / GTA", "seeds": ["gta rp", "gta 6"], "needs_text": False, "needs_speech": True},
    "streaming": {"label": "Streaming / streamer clips", "seeds": ["streamer clips", "kai cenat"], "needs_text": False,
                  "needs_speech": True},
    "lifestyle": {"label": "Lifestyle / gym", "seeds": ["gym", "day in my life"], "needs_text": False, "needs_speech": False},
}

# Handles are best guesses and stay unverified until a provider confirms them.
WATCHLIST_SEED = [
    ("kaicenat", "Kai Cenat"), ("ddg", "DDG"), ("deshaefrost", "Deshae Frost"), ("plaqueboymax", "PlaqueBoyMax"),
    ("dukedennis", "Duke Dennis"), ("fanum", "Fanum"), ("ishowspeed", "IShowSpeed"), ("raud", "Raud"),
    ("lacy", "Lacy"), ("stableronaldo", "Stable Ronaldo"), ("jasontheween", "JasonTheWeen"),
    ("marlon", "Marlon"), ("rakai", "Rakai"),
]

DEFAULTS = {
    "audience_profile": AUDIENCE_PROFILE,
    "categories": CATEGORIES,
    "posting_slots_et": ["16:00", "19:00"],
    "watchlist_creators_per_day": 2,
    "radar_hour_et": 7,
}


def run(db: Session) -> dict:
    added = {"settings": 0, "creators": 0}
    for k, v in DEFAULTS.items():
        if db.get(Setting, k) is None:
            db.add(Setting(key=k, value=v))
            added["settings"] += 1
    existing = set(db.scalars(select(Creator.handle)))
    for handle, label in WATCHLIST_SEED:
        if handle not in existing:
            db.add(Creator(handle=handle, label=label, role="inspiration", source="seed", verified=False))
            added["creators"] += 1
    db.flush()
    return added


def get_setting(db: Session, key: str):
    row = db.get(Setting, key)
    return row.value if row is not None else DEFAULTS.get(key)
