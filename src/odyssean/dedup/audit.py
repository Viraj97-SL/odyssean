"""Run dedup over the clean layer, record every merge, and explain them (FR-19).

`run_dedup` reads only the `job` table: no connector and no network are involved, so it can be
re-run from clean at any time. It recomputes every cluster from scratch (exact key first, then
fuzzy over the remaining canonical postings), rewrites `dedup_cluster_id` and `is_canonical`, and
replaces the `dedup_merge` rows, so a re-run reproduces the same result for the same data.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update

from odyssean.config.settings import DedupSettings
from odyssean.dedup.exact import exact_merges
from odyssean.dedup.fuzzy import fuzzy_merges
from odyssean.dedup.models import Candidate, Merge, MergeRule
from odyssean.storage.tables import dedup_merge
from odyssean.storage.tables import job as job_table


@dataclass(frozen=True)
class DedupResult:
    """Counts for the run report."""

    jobs: int
    merged: int
    by_rule: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class MergeRecord:
    job_id: str
    merged_into: str
    rule: str
    similarity: float
    params: dict[str, Any]


@dataclass(frozen=True)
class Member:
    job_id: str
    title: str
    company_name: str
    source: str
    is_canonical: bool


@dataclass(frozen=True)
class Explanation:
    job_id: str
    cluster_id: str
    is_canonical: bool
    merge: MergeRecord | None  # how this job was merged away, if it was
    members: tuple[Member, ...]
    merges: tuple[MergeRecord, ...]  # every merge in the cluster


def _load_candidates(conn: Connection) -> list[Candidate]:
    rows = conn.execute(
        select(
            job_table.c.job_id,
            job_table.c.company_norm,
            job_table.c.title,
            job_table.c.location_raw,
            job_table.c.description_text,
            job_table.c.first_seen_at,
        )
    )
    return [Candidate(*row) for row in rows]


def _resolve(merges: list[Merge], job_ids: list[str]) -> dict[str, str]:
    """Final canonical job id for every job, following merge chains to their root."""
    parent = {m.job_id: m.merged_into for m in merges}
    roots: dict[str, str] = {}
    for job_id in job_ids:
        root = job_id
        while root in parent:
            root = parent[root]
        roots[job_id] = root
    return roots


def _merge_rows(merges: list[Merge], roots: dict[str, str], params: DedupSettings) -> list[Any]:
    fuzzy_params = params.model_dump()
    return [
        {
            "job_id": m.job_id,
            "merged_into": m.merged_into,
            "cluster_id": roots[m.job_id],
            "rule": m.rule.value,
            "similarity": m.similarity,
            "params": fuzzy_params if m.rule is MergeRule.MINHASH_LSH else {},
        }
        for m in merges
    ]


def _write_clusters(conn: Connection, roots: dict[str, str]) -> None:
    current = {
        r.job_id: (r.dedup_cluster_id, r.is_canonical)
        for r in conn.execute(
            select(job_table.c.job_id, job_table.c.dedup_cluster_id, job_table.c.is_canonical)
        )
    }
    for job_id, root in roots.items():
        wanted = (root, root == job_id)
        if current.get(job_id) != wanted:
            conn.execute(
                update(job_table)
                .where(job_table.c.job_id == job_id)
                .values(dedup_cluster_id=wanted[0], is_canonical=wanted[1])
            )


def run_dedup(conn: Connection, params: DedupSettings) -> DedupResult:
    """Recompute clusters and the merge audit trail for the whole clean layer."""
    candidates = _load_candidates(conn)
    exact = exact_merges(candidates)
    merged_away = {m.job_id for m in exact}
    fuzzy = fuzzy_merges([c for c in candidates if c.job_id not in merged_away], params)
    merges = [*exact, *fuzzy]
    roots = _resolve(merges, [c.job_id for c in candidates])
    _write_clusters(conn, roots)
    conn.execute(delete(dedup_merge))
    rows = _merge_rows(merges, roots, params)
    if rows:
        conn.execute(insert(dedup_merge), rows)
    return DedupResult(len(candidates), len(merges), dict(Counter(m.rule.value for m in merges)))


def _record(row: Any) -> MergeRecord:
    return MergeRecord(row.job_id, row.merged_into, row.rule, row.similarity, dict(row.params))


def explain(conn: Connection, job_id: str) -> Explanation | None:
    """The evidence behind a job's cluster, or None when the job does not exist."""
    head = conn.execute(
        select(job_table.c.dedup_cluster_id, job_table.c.is_canonical).where(
            job_table.c.job_id == job_id
        )
    ).first()
    if head is None:
        return None
    cluster_id: str = head.dedup_cluster_id
    members = tuple(
        Member(r.job_id, r.title, r.company_name, r.source, r.is_canonical)
        for r in conn.execute(
            select(
                job_table.c.job_id,
                job_table.c.title,
                job_table.c.company_name,
                job_table.c.source,
                job_table.c.is_canonical,
            )
            .where(job_table.c.dedup_cluster_id == cluster_id)
            .order_by(job_table.c.first_seen_at, job_table.c.job_id)
        )
    )
    merges = tuple(
        _record(r)
        for r in conn.execute(
            select(dedup_merge)
            .where(dedup_merge.c.cluster_id == cluster_id)
            .order_by(dedup_merge.c.job_id)
        )
    )
    own = next((m for m in merges if m.job_id == job_id), None)
    return Explanation(job_id, cluster_id, bool(head.is_canonical), own, members, merges)


def _describe(record: MergeRecord) -> str:
    return (
        f"{record.job_id} merged into {record.merged_into} by rule {record.rule}, "
        f"similarity {record.similarity:.3f}"
    )


def render_explanation(result: Explanation | None) -> str:
    """Plain text for `odyssean dedup explain`."""
    if result is None:
        return "job not found"
    lines = [f"job {result.job_id}  cluster {result.cluster_id}"]
    if not result.merges:
        lines.append("no merges: this posting is unique.")
        return "\n".join(lines)
    if result.merge is not None:
        lines.append(f"duplicate: {_describe(result.merge)}")
    else:
        lines.append("canonical member of its cluster.")
    lines.append("members:")
    for member in result.members:
        tag = " (canonical)" if member.is_canonical else ""
        lines.append(
            f"  {member.job_id}{tag}  {member.source}  {member.company_name}: {member.title}"
        )
    lines.append("merges:")
    lines.extend(f"  {_describe(m)}" for m in result.merges)
    return "\n".join(lines)
