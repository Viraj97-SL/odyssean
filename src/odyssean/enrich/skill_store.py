"""Normalised skills: the `skill` dimension and the `job_skill` fact rows (SPEC-004 FR-7).

`job_enrichment.skills` stays as the compatible JSON column; these tables hold the same
extraction in a form SQL can group, join and trend. A skill's id is the casefolded slug of its
canonical label (the lexicon id is not kept in the stored enrichment). The match kind decides the
confidence: a curated alias match is 1.0, an ESCO-label match 0.8, a heuristic, not a measurement
(ADR-0010).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from functools import cache
from typing import Any, Final

from sqlalchemy import Connection, delete, insert, select

from odyssean.enrich.skills import default_matcher
from odyssean.storage.tables import job_skill, skill

LEXICON_SOURCE: Final = "lexicon"
ESCO_SOURCE: Final = "esco"
CONFIDENCE: Final[Mapping[str, float]] = {LEXICON_SOURCE: 1.0, ESCO_SOURCE: 0.8}
SKILL_ID_MAX: Final = 96
_SLUG_BREAK: Final = re.compile(r"[^\w+#.]+")
_ESCO_ID_PREFIX: Final = "esco:"


def skill_id_for(label: str) -> str:
    """Stable id for a canonical skill label (`C++` and `C#` stay distinct from `C`)."""
    slug = _SLUG_BREAK.sub("-", label.casefold()).strip("-")
    return slug[:SKILL_ID_MAX] or "skill"


@cache
def _origins() -> dict[str, str]:
    """Canonical label to the kind of match that produces it."""
    return {
        entry.label: ESCO_SOURCE if sid.startswith(_ESCO_ID_PREFIX) else LEXICON_SOURCE
        for sid, entry in default_matcher().skills.items()
    }


def skill_rows(
    job_id: str, skills: Sequence[Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The `skill` and `job_skill` rows for one job's extracted skills (one per distinct skill)."""
    dims: dict[str, dict[str, Any]] = {}
    links: dict[str, dict[str, Any]] = {}
    origins = _origins()
    for item in skills:
        label = str(item["label"])
        sid = skill_id_for(label)
        if sid in links:
            continue
        origin = origins.get(label, LEXICON_SOURCE)
        dims[sid] = {
            "skill_id": sid,
            "name": label,
            "category": None,
            "esco_uri": item.get("esco_uri"),
        }
        links[sid] = {
            "job_id": job_id,
            "skill_id": sid,
            "evidence": item.get("alias"),
            "source": origin,
            "confidence": CONFIDENCE[origin],
        }
    return list(dims.values()), list(links.values())


def write_job_skills(conn: Connection, enrichment_rows: Sequence[Mapping[str, Any]]) -> None:
    """Replace the `job_skill` rows of the given enriched jobs and add any new `skill` rows."""
    if not enrichment_rows:
        return
    dims: dict[str, dict[str, Any]] = {}
    links: list[dict[str, Any]] = []
    for row in enrichment_rows:
        job_dims, job_links = skill_rows(row["job_id"], row.get("skills") or [])
        dims.update({d["skill_id"]: d for d in job_dims})
        links.extend(job_links)
    conn.execute(
        delete(job_skill).where(job_skill.c.job_id.in_([r["job_id"] for r in enrichment_rows]))
    )
    if dims:
        stored = set(
            conn.execute(select(skill.c.skill_id).where(skill.c.skill_id.in_(list(dims)))).scalars()
        )
        fresh = [row for sid, row in dims.items() if sid not in stored]
        if fresh:
            conn.execute(insert(skill), fresh)
    if links:
        conn.execute(insert(job_skill), links)
