"""Radar audit: for every idea in a stored radar run, where it came from and why it was picked.

Used to verify recommendations in production from the Railway logs (no PII: ideas, public
search phrases and public creator posts only)."""
from __future__ import annotations

from sqlalchemy import select

from . import intel
from .models import RadarIdea, RadarRun, SearchSnapshot


def _search_sources(db, keyword: str) -> list[str]:
    """Which TikTok search lists contained this phrase (general trending / personalized / related to a seed)."""
    k = keyword.lower()
    out = []
    for s in db.scalars(select(SearchSnapshot).order_by(SearchSnapshot.observed_at.desc()).limit(400)):
        if any(x.lower() == k for x in (s.keywords or [])):
            tag = s.kind if s.kind != "related" else f"related to '{s.seed}'"
            if tag not in out:
                out.append(tag)
    return out


def run_audit(db, run: RadarRun) -> dict:
    ideas = db.scalars(select(RadarIdea).where(RadarIdea.run_id == run.id).order_by(RadarIdea.rank)).all()
    rows = []
    for i in ideas:
        ev = i.evidence or []
        comps = next((e.get("items") for e in ev if isinstance(e, dict) and e.get("kind") == "comparables"), []) or []
        kw = i.title if i.kind == "search_trend" else None
        rows.append({
            "rank": i.rank, "kind": i.kind, "category": i.category, "title": (i.title or "")[:120],
            "score": i.score, "confidence": i.confidence,
            "sources": sorted({e.get("source") for e in ev if isinstance(e, dict) and e.get("source")}),
            "search_lists": _search_sources(db, kw) if kw else None,
            "lexicon_categories": intel.categorize(i.title or ""),
            "components": {k: [v.get("value"), v.get("label")] for k, v in (i.components or {}).items()},
            "comparables": [f"@{c.get('handle')} {c.get('outlier_score')}x" for c in comps][:4],
            "brand_fit": (i.components or {}).get("brand_fit"),
        })
    return {"run_id": run.id, "version": run.algorithm_version, "date_et": str(run.date_et),
            "inputs": run.inputs, "ideas": rows}


def latest(db, version: str | None = None, exclude_version: str | None = None) -> RadarRun | None:
    q = select(RadarRun).order_by(RadarRun.id.desc())
    if version:
        q = q.where(RadarRun.algorithm_version == version)
    if exclude_version:
        q = q.where(RadarRun.algorithm_version != exclude_version)
    return db.scalars(q.limit(1)).first()
