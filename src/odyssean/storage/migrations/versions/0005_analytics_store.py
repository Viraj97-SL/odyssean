"""analytics store: skills, observations, snapshot metrics, companies and two views

Revision ID: 0005
Revises: 0004

Adds `skill`, `job_skill`, `job_observation`, `snapshot`, `snapshot_metric` and `company`,
back-fills `skill` and `job_skill` from `job_enrichment.skills` (the JSON column stays), and
creates the views `v_job_full` and `v_role_skill_salary`. The view SQL is plain ANSI except the
skill-name aggregation, which differs between SQLite (`group_concat`) and PostgreSQL
(`string_agg`).
"""

import re
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BACKFILL_CHUNK = 1000
SKILL_ID_MAX = 96
_SLUG_BREAK = re.compile(r"[^\w+#.]+")

_JOB_FULL = """
CREATE VIEW v_job_full AS
SELECT
    j.job_id, j.source, j.source_job_id, j.source_url, j.title,
    j.company_name, j.company_norm, j.employer_id,
    j.city, j.region, j.country, j.employment_type,
    j.salary_min, j.salary_max, j.salary_currency, j.salary_period,
    j.posted_at, j.first_seen_at, j.last_seen_at, j.closed_at,
    j.dedup_cluster_id, j.is_canonical,
    e.role_family, e.seniority, e.work_model, e.salary_source,
    e.salary_annual_gbp_min, e.salary_annual_gbp_max,
    e.employer_is_licensed_sponsor, e.offers_sponsorship, e.citizens_only, e.is_agency,
    emp.name AS employer_name, emp.ats_vendor AS employer_ats_vendor,
    c.display_name AS company_display_name,
    (SELECT __SKILL_NAMES__
       FROM job_skill js JOIN skill s ON s.skill_id = js.skill_id
      WHERE js.job_id = j.job_id) AS skills
FROM job j
LEFT JOIN job_enrichment e ON e.job_id = j.job_id
LEFT JOIN employer emp ON emp.employer_id = j.employer_id
LEFT JOIN company c ON c.company_norm = j.company_norm
"""

_ROLE_SKILL_SALARY = """
CREATE VIEW v_role_skill_salary AS
SELECT
    role_family, skill_id, skill, category,
    COUNT(*) AS n_jobs,
    COUNT(salary_gbp) AS n_with_salary,
    AVG(salary_gbp) AS avg_salary_gbp,
    MIN(salary_gbp) AS min_salary_gbp,
    MAX(salary_gbp) AS max_salary_gbp
FROM (
    SELECT
        e.role_family AS role_family, s.skill_id AS skill_id, s.name AS skill,
        s.category AS category,
        (COALESCE(e.salary_annual_gbp_min, e.salary_annual_gbp_max)
         + COALESCE(e.salary_annual_gbp_max, e.salary_annual_gbp_min)) / 2 AS salary_gbp
    FROM job j
    JOIN job_enrichment e ON e.job_id = j.job_id
    JOIN job_skill js ON js.job_id = j.job_id
    JOIN skill s ON s.skill_id = js.skill_id
    WHERE j.is_canonical AND j.closed_at IS NULL
) open_skill_jobs
GROUP BY role_family, skill_id, skill, category
"""


def skill_id_for(label: str) -> str:
    """The stable id of a skill: its casefolded label with runs of other characters as `-`.

    A copy of `odyssean.enrich.skill_store.skill_id_for`, kept here so the migration does not
    change when application code does (a test asserts the two agree).
    """
    slug = _SLUG_BREAK.sub("-", label.casefold()).strip("-")
    return slug[:SKILL_ID_MAX] or "skill"


def _skill_names_aggregate(dialect: str) -> str:
    if dialect == "postgresql":
        return "string_agg(s.name, ', ' ORDER BY s.name)"
    return "group_concat(s.name, ', ')"


def _create_tables() -> None:
    op.create_table(
        "skill",
        sa.Column("skill_id", sa.String(length=96), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("esco_uri", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("skill_id", name=op.f("pk_skill")),
    )
    op.create_table(
        "job_skill",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("skill_id", sa.String(length=96), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(
            ["job_id"], ["job.job_id"], name=op.f("fk_job_skill_job_id_job"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["skill_id"], ["skill.skill_id"], name=op.f("fk_job_skill_skill_id_skill")
        ),
        sa.PrimaryKeyConstraint("job_id", "skill_id", name=op.f("pk_job_skill")),
    )
    op.create_index(op.f("ix_job_skill_skill_id"), "job_skill", ["skill_id"], unique=False)
    _create_observation_and_snapshot_tables()
    op.create_table(
        "company",
        sa.Column("company_norm", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("employer_id", sa.String(length=64), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("company_norm", name=op.f("pk_company")),
    )
    op.create_index(op.f("ix_company_employer_id"), "company", ["employer_id"], unique=False)


def _create_observation_and_snapshot_tables() -> None:
    money = sa.Numeric(14, 2, asdecimal=True)
    op.create_table(
        "job_observation",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_open", sa.Boolean(), nullable=False),
        sa.Column("salary_min", money, nullable=True),
        sa.Column("salary_max", money, nullable=True),
        sa.Column("salary_currency", sa.String(length=3), nullable=True),
        sa.Column("salary_period", sa.String(length=16), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["run.run_id"], name=op.f("fk_job_observation_run_id_run")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_observation")),
        sa.UniqueConstraint("run_id", "job_id", name=op.f("uq_job_observation_run_id_job_id")),
    )
    op.create_index(op.f("ix_job_observation_job_id"), "job_observation", ["job_id"], unique=False)
    op.create_table(
        "snapshot",
        sa.Column("snapshot_id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("week", sa.String(length=10), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["run.run_id"], name=op.f("fk_snapshot_run_id_run")),
        sa.PrimaryKeyConstraint("snapshot_id", name=op.f("pk_snapshot")),
    )
    op.create_index(op.f("ix_snapshot_week"), "snapshot", ["week"], unique=False)
    op.create_table(
        "snapshot_metric",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("metric", sa.String(length=64), nullable=False),
        sa.Column("dimension", sa.String(length=64), nullable=True),
        sa.Column("key", sa.Text(), nullable=True),
        sa.Column("dimension2", sa.String(length=64), nullable=True),
        sa.Column("key2", sa.Text(), nullable=True),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("n", sa.Integer(), nullable=True),
        sa.Column("suppressed", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshot.snapshot_id"],
            name=op.f("fk_snapshot_metric_snapshot_id_snapshot"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_snapshot_metric")),
    )
    op.create_index(
        op.f("ix_snapshot_metric_snapshot_id"), "snapshot_metric", ["snapshot_id"], unique=False
    )
    op.create_index("ix_snapshot_metric_metric", "snapshot_metric", ["metric"], unique=False)


def _backfill_skills(conn: sa.Connection) -> None:
    """Fill `skill` and `job_skill` from the JSON skills of already-enriched jobs."""
    enrichment = sa.table(
        "job_enrichment", sa.column("job_id", sa.String), sa.column("skills", sa.JSON)
    )
    skill = sa.table(
        "skill",
        sa.column("skill_id"),
        sa.column("name"),
        sa.column("category"),
        sa.column("esco_uri"),
    )
    job_skill = sa.table(
        "job_skill",
        sa.column("job_id"),
        sa.column("skill_id"),
        sa.column("evidence"),
        sa.column("source"),
        sa.column("confidence"),
    )
    known: set[str] = set()
    last = ""
    while True:
        chunk = conn.execute(
            sa.select(enrichment.c.job_id, enrichment.c.skills)
            .where(enrichment.c.job_id > last)
            .order_by(enrichment.c.job_id)
            .limit(BACKFILL_CHUNK)
        ).all()
        if not chunk:
            return
        last = chunk[-1][0]
        _backfill_chunk(conn, chunk, known, skill, job_skill)


def _backfill_chunk(
    conn: sa.Connection, chunk: Sequence[Any], known: set[str], skill: Any, job_skill: Any
) -> None:
    new_skills: dict[str, dict[str, Any]] = {}
    links: list[dict[str, Any]] = []
    for job_id, skills in chunk:
        seen: set[str] = set()
        for item in skills if isinstance(skills, list) else []:
            label = item.get("label") if isinstance(item, dict) else None
            if not isinstance(label, str) or not label.strip():
                continue
            sid = skill_id_for(label)
            if sid in seen:
                continue
            seen.add(sid)
            if sid not in known:
                new_skills[sid] = {
                    "skill_id": sid,
                    "name": label,
                    "category": None,
                    "esco_uri": item.get("esco_uri"),
                }
            links.append(
                {
                    "job_id": job_id,
                    "skill_id": sid,
                    "evidence": item.get("alias"),
                    "source": "backfill",
                    "confidence": None,
                }
            )
    if new_skills:
        stored = set(
            conn.execute(
                sa.select(skill.c.skill_id).where(skill.c.skill_id.in_(list(new_skills)))
            ).scalars()
        )
        fresh = [row for sid, row in new_skills.items() if sid not in stored]
        if fresh:
            conn.execute(sa.insert(skill), fresh)
        known.update(new_skills)
    if links:
        conn.execute(sa.insert(job_skill), links)


def upgrade() -> None:
    _create_tables()
    conn = op.get_bind()
    _backfill_skills(conn)
    aggregate = _skill_names_aggregate(conn.dialect.name)
    op.execute(_JOB_FULL.replace("__SKILL_NAMES__", aggregate))
    op.execute(_ROLE_SKILL_SALARY)


def downgrade() -> None:
    op.execute("DROP VIEW v_role_skill_salary")
    op.execute("DROP VIEW v_job_full")
    op.drop_index(op.f("ix_company_employer_id"), table_name="company")
    op.drop_table("company")
    op.drop_index("ix_snapshot_metric_metric", table_name="snapshot_metric")
    op.drop_index(op.f("ix_snapshot_metric_snapshot_id"), table_name="snapshot_metric")
    op.drop_table("snapshot_metric")
    op.drop_index(op.f("ix_snapshot_week"), table_name="snapshot")
    op.drop_table("snapshot")
    op.drop_index(op.f("ix_job_observation_job_id"), table_name="job_observation")
    op.drop_table("job_observation")
    op.drop_index(op.f("ix_job_skill_skill_id"), table_name="job_skill")
    op.drop_table("job_skill")
    op.drop_table("skill")
