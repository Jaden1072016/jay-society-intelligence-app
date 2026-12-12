"""Research Intelligence V4: originality classifier, three engines, SEO validation, weights, and an acceptance test
that re-scores the 80 real breakout videos cached from production on 2026-12-12 (no provider calls)."""
import datetime as dt
import json
from collections import Counter

import pytest

from jsi import classify, concepts, radar, seed, seo, validate
from jsi.db import session_scope
from jsi.models import Setting

UTC = dt.timezone.utc
ROWS = json.load(open("tests/fixtures/prod_breakouts_2026-12-12.json"))
BY = {}
for r in ROWS:
    BY.setdefault(r["handle"], r)


def _display(r, i):
    a = r["analysis"] or {}
    f, h, e, x = (a.get(k) or {} for k in ("format", "hook_0_3s", "effort", "execution"))
    return {"id": i, "video_id": r["video_id"], "handle": r["handle"], "url": r["url"], "caption": r["caption"],
            "views": r["views"], "outlier_score": r["outlier"], "creator_median": r["median"], "followers": r["followers"],
            "duration_s": r["duration_s"], "posted_at": r["posted"], "concept": a.get("concept"),
            "hook_visual": h.get("visual"), "hook_audio": h.get("audio"), "hook_text": h.get("text"),
            "template": f.get("template"), "style": f.get("style"), "effort": e.get("time"), "pacing": x.get("pacing"),
            "barrier": e.get("barrier"), "query_key": r["search"], "source": r["source"], "observed_at": r["observed"]}


def _gathered(prof=None):
    items = [({"handle": r["handle"], "caption": r["caption"], "analysis": r["analysis"] or {}, "followers": r["followers"]},
              _display(r, i), r["search"], dt.datetime.fromisoformat(r["posted"])) for i, r in enumerate(ROWS)]
    now = dt.datetime(2026, 12, 12, 9, tzinfo=UTC)
    return radar.gather_items(items, dict(seed.CATEGORIES), prof or dict(seed.AUDIENCE_PROFILE),
                              dict(seed.WATCHLIST_SEED), now), now


@pytest.mark.parametrize("handle,expected", [
    ("meenuhh", "original_gameplay"),          # reacts to a clip of herself playing GTA RP
    ("cgeebs9", "original_personality"),       # dating-app storytime, talking head
    ("joscrew05", "original_commentary"),      # critiques a skit with real commentary
    ("isojudy", "original_personality"),
    ("byteofstream", "repost_influencer_clip"),  # Kai Cenat clip
    ("coreboys_clips4", "repost_influencer_clip"),  # Lacy clip
    ("n3onwiredclips", "repost_influencer_clip"),
    ("gtaivdailyclipps", "repost_influencer_clip"),  # IShowSpeed top-5 compilation
    ("minkymajesty", "music_edit"),
    ("user2401156946839", "low_effort_repost"),  # South Park + mobile game
    ("qingrin246", "low_effort_repost"),       # Pop the Balloon reposts
    ("mukbangg.12", "faceless_compilation"),
])
def test_classifier_on_real_breakouts(handle, expected):
    assert classify.classify(BY[handle])["type"] == expected


def test_username_alone_never_makes_a_repost():
    r = dict(BY["cgeebs9"], handle="dailyclipshub")
    c = classify.classify(r)
    assert c["engine"] == "original" and any("weak signal" in s for s in c["signals"])


def test_watchlist_creator_goes_to_influencer_engine():
    assert classify.classify(dict(BY["cgeebs9"], handle="kaicenat"), watchlist={"kaicenat"})["engine"] == "influencer"


def test_dance_is_not_penalised_for_no_speech():
    assert classify.personality("original_performance", "dance") >= classify.personality("original_gameplay", "gta")


def test_seo_rejects_unrelated_truncated_and_famous_terms():
    v = seo.vocab("Storytime: the compliment that ended the talking stage", "dating storytime rizz fail")
    cap = "The audacity #dating #datingapps #baddatestory #datingstor... #datingstorytime"
    assert "datingstor" in seo.truncated_tags(cap) and "datingstor" not in seo.caption_tags(cap)
    assert seo.check_tag("datingstorytime", v, "", ["kai cenat"])[0]
    assert not seo.check_tag("kaicenat", v, "storytime", ["kai cenat"])[0]
    assert not seo.check_tag("fyp", v, "", [])[0]
    assert not seo.check_tag("lilycollins", v, "", [])[0]
    for bad in ("best dating apps 2026", "Rizz ai", "kai cenat avengers", "reacting to music"):
        assert not seo.check_keyword(bad, v, "storytime", ["kai cenat"])[0], bad
    assert seo.check_keyword("dating storytime", v, "", [])[0]


def test_engines_on_cached_production_research():
    g, _now = _gathered()
    el = [p for p in g["pool"] if p["eligible"]]
    engines = Counter(p["c"]["engine"] for p in el)
    originals = {p["d"]["handle"] for p in el if p["c"]["engine"] == "original"}
    assert engines["original"] == 18 and engines["culture"] >= 55
    assert {"meenuhh", "cgeebs9", "joscrew05", "toliverlynch", "r.awdah"} <= originals
    # no clip page of a famous streamer is treated as original evidence
    assert not any(p["c"]["famous"] for p in el if p["c"]["engine"] == "original")
    assert g["rejected"] == {"duplicate": 1, "excluded": 1}  # Pop the Balloon "kids" video + byteofstream twice


def test_acceptance_rescored_recommendations_are_original_on_brand_and_clean():
    """The radar-4 ideas built from the cached 80: original-creator proof only, at most one gaming idea, no repost
    page as inspiration, specific titles, and hashtags/keywords that are about the exact video."""
    g, now = _gathered()
    cands = radar.candidates(g, {}, now)
    picked, held = radar.pick(cands, seed.AUDIENCE_PROFILE["content_preferences"], 12)
    assert 3 <= len(picked) <= 5
    assert sum(1 for c in picked if c["cat"] in radar.GAMING) <= 1
    assert Counter(c["cat"] for c in picked).most_common(1)[0][1] <= 2
    assert {c["cat"] for c in picked} >= {"rizz", "reactions"}
    topics = radar.culture_topics(g["pool"], g["known"])
    for c in picked:
        b = radar.brief(c, g, topics.get(c["cat"], []), [], "2026-12-12")
        assert all(x["engine"] == "original" for x in b["inspiration"])
        assert not any("clip" in x["handle"] for x in b["inspiration"])
        assert c["components"]["viewer_alignment"]["value"] <= 0.9  # never an automatic perfect audience score
        assert c["components"]["viewer_alignment"]["label"] == "inferred"
        assert not b["concept"].lower().startswith(("a ", "you react to a dramatic"))
        for k in ("record", "instructions", "entertainment", "why_audience", "why_return", "hook", "caption"):
            assert b[k], k
        idea = " ".join([b["concept"], b["record"], " ".join(b["instructions"]), b["hook"]]).lower()
        for h in b["hashtags"]:
            t = h["tag"].lstrip("#")
            assert seo.TAG_RE.match(t) and t not in seo.GENERIC_TAGS
            assert not any(n.replace(" ", "") in t for n in ("kaicenat", "lacy", "ishowspeed", "flightreacts")) or \
                t in idea
        for k in b["keywords"]:
            assert not any(w in seo.DENY_WORDS for w in k["keyword"].lower().split())
        if c["cat"] == "gta":
            assert [x["handle"] for x in b["inspiration"]] == ["meenuhh"]
            assert c["conf"] != "high"  # one creator
    # culture is context, never proof: its topics appear as trend evidence
    gta = topics.get("gta", [])
    assert gta and gta[0]["topic"] == "gta6"


def test_research_weights_and_v3_merge_keep_owner_edits():
    with session_scope() as db:
        seed.run(db)
        cats = db.get(Setting, "categories")
        v2 = {k: (dict(c) if isinstance(c, dict) else c) for k, c in cats.value.items()}
        v2["_version"] = 2
        v2["reactions"]["label"] = "Reactions"  # old default label -> renamed
        v2["gta"]["label"] = "My GTA"           # owner edit -> kept
        for k in v2:
            if not k.startswith("_"):
                v2[k].pop("research_weight", None)
        cats.value = v2
        prof = db.get(Setting, "audience_profile")
        p2 = dict(prof.value, version=2, interests=seed.V2_INTERESTS, exclude_terms=["kids"])
        for k in ("known_creators", "content_preferences"):
            p2.pop(k, None)
        prof.value = p2
    with session_scope() as db:
        out = seed.run(db)
        assert {"audience_profile", "categories"} <= set(out["upgraded"])
        c = seed.categories(db)
        assert c["reactions"]["label"] == "Reactions & commentary" and c["gta"]["label"] == "My GTA"
        assert c["videochat"]["research_weight"] == 15 and c["streaming"]["research_weight"] == 5
        assert sum(x["research_weight"] for x in c.values()) == 100
        p = seed.profile(db)
        assert "trading" in p["exclude_terms"] and "kids" in p["exclude_terms"]
        assert "dating humor" in p["interests"] and p["content_preferences"]["max_gaming_ideas"] == 1
        assert "kai cenat" in p["known_creators"]


def test_validation_of_weights_and_preferences():
    c = {k: dict(v) for k, v in seed.CATEGORIES.items()}
    c["gta"]["research_weight"] = 150
    with pytest.raises(validate.Invalid):
        validate.categories(c)
    p = dict(seed.AUDIENCE_PROFILE, content_preferences={"max_ideas": 3, "max_gaming_ideas": 0})
    assert validate.profile(p)["content_preferences"] == {"max_ideas": 3, "max_gaming_ideas": 0}
    with pytest.raises(validate.Invalid):
        validate.profile(dict(p, content_preferences={"max_ideas": 50}))
    with pytest.raises(validate.Invalid):
        validate.profile(dict(p, content_preferences={"surprise": 1}))


def test_every_library_archetype_is_complete():
    for cat, archs in concepts.LIBRARY.items():
        assert cat in seed.CATEGORIES
        for a in archs:
            for k in ("key", "match", "variants", "entertainment", "why_audience", "why_return"):
                assert a.get(k), (cat, k)
            for v in a["variants"]:
                for k in ("title", "record", "hook", "steps", "caption", "keywords", "tags"):
                    assert v.get(k), (cat, a["key"], k)
                assert all(seo.TAG_RE.match(t) for t in v["tags"])


def test_related_searches_must_describe_the_idea_not_the_category():
    """Production regression 2026-12-12: 'reaction time' and 'rizz lines' passed on category words."""
    g, now = _gathered()
    cands = radar.candidates(g, {"reactions": ["reaction time", "Reacting to"], "rizz": ["rizz lines", "rizz", "dating skit"],
                                 "gta": ["gta rp gaming laptop", "gta rp funny moments"]}, now)
    picked, _ = radar.pick(cands, seed.AUDIENCE_PROFILE["content_preferences"], 12)
    kws = {c["arch"]["key"]: [k["keyword"] for k in radar.brief(c, g, [], [], "2026-12-12")["keywords"]] for c in picked}
    assert "reaction time" not in kws["transformative_commentary"]
    assert "rizz lines" not in kws["dating_skit"] and "rizz" not in kws["dating_skit"]
    assert "gta rp gaming laptop" not in kws["rp_self_react"] and "gta rp funny moments" in kws["rp_self_react"]
