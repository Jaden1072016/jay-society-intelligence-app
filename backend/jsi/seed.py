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
    "categories": CATEGORIES,
    "posting_slots_et": ["16:00", "19:00"],
    "vidiq_plan": {},
    "radar_hour_et": 7,
}


def run(db: Session) -> dict:
    added = {"settings": 0, "creators": 0}
    for k, v in DEFAULTS.items():
        if db.get(Setting, k) is None:
            db.add(Setting(key=k, value=v))
            added["settings"] += 1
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
    return added


def get_setting(db: Session, key: str):
    row = db.get(Setting, key)
    return row.value if row is not None else DEFAULTS.get(key)
