"""NFR-1 measurement on a synthetic load (T79, EXP-004).

`measure_load` fills the raw layer with N synthetic postings (about one in ten a repost of an
earlier one, so exact and fuzzy dedup both have work), then times each offline stage: normalise
from raw, dedup, enrich. It finishes with the query p95 of the fixed baseline query set. Every
number comes from an injected clock. The targets are provisional (NFR-1) and are replaced by the
EXP-001 baseline: 50,000 postings through normalise, dedup and enrich in under 10 minutes, which
this module scales linearly to any load size.

Not measured here, and said so in the report: ingestion of 300 employer boards (it needs the
network at declared rate limits) and `snapshot build` on 100,000 jobs (the command is a stub
until T68).

Run it for the record: `python -m odyssean.metrics.perf --jobs 100000 --out perf.json`.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Connection, Engine, func, insert, select

from odyssean.config.settings import Settings
from odyssean.dedup.audit import run_dedup
from odyssean.enrich.stage import enrich_pending
from odyssean.metrics.functions import percentile
from odyssean.metrics.replay import Clock, time_queries
from odyssean.normalise.store import rebuild_clean_from_raw
from odyssean.storage.engine import create_db_engine
from odyssean.storage.layers import Layer, clear_layer
from odyssean.storage.tables import job, metadata, raw_posting, run

REFERENCE_JOBS: Final = 50_000
REFERENCE_BUDGET_SECONDS: Final = 600.0  # NFR-1: normalise + dedup + enrich of 50,000 in 10 min
SNAPSHOT_JOBS: Final = 100_000
SNAPSHOT_BUDGET_SECONDS: Final = 120.0  # NFR-1: snapshot build on 100,000 jobs in 2 min
PERF_RUN_ID: Final = "perf-load"
FETCHED_AT: Final = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
REPOST_EVERY: Final = 10
CHUNK: Final = 5_000
SOURCES: Final = ("greenhouse", "lever", "ashby", "smartrecruiters", "adzuna")
ROLES: Final = (
    "Machine Learning Engineer",
    "Data Scientist",
    "AI Engineer",
    "Data Engineer",
    "Research Scientist",
    "MLOps Engineer",
)
LEVELS: Final = ("", "Junior ", "Senior ", "Lead ", "Principal ")
CITIES: Final = ("London", "Manchester", "Edinburgh", "Bristol", "Leeds", "Cambridge")
STACKS: Final = (
    "Python, PyTorch and SQL",
    "Python, TensorFlow and Apache Spark",
    "Python, scikit-learn and pandas",
    "Python, LangChain and RAG",
)
DOMAINS: Final = (
    "fraud detection",
    "demand forecasting",
    "search ranking",
    "medical imaging",
    "recommendation",
    "speech recognition",
    "credit risk",
    "route planning",
    "document understanding",
    "energy trading",
    "customer support",
    "drug discovery",
    "computer vision for retail",
    "supply chain",
    "ad bidding",
    "legal review",
)
TEAMS: Final = ("platform", "applied research", "product", "data foundations", "growth")
COMPANY_COUNT: Final = 5_000


class StageSeconds(BaseModel):
    model_config = ConfigDict(frozen=True)

    normalise: float
    dedup: float
    enrich: float

    @property
    def total(self) -> float:
        return self.normalise + self.dedup + self.enrich


class PerfReport(BaseModel):
    """What one measurement found (no timestamps; the numbers vary with the machine)."""

    model_config = ConfigDict(frozen=True)

    jobs_loaded: int
    jobs_clean: int
    merged: int
    stage_seconds: StageSeconds
    reprocess_seconds: float
    budget_seconds: float
    within_budget: bool
    query_p95_ms: float | None
    snapshot_build: str


def reprocess_budget_seconds(jobs: int) -> float:
    """The NFR-1 reprocess budget scaled linearly from 50,000 postings in 10 minutes."""
    return REFERENCE_BUDGET_SECONDS * jobs / REFERENCE_JOBS


def synthetic_rows(count: int) -> Iterator[dict[str, Any]]:
    """`raw_posting` rows, a pure function of the index; every tenth repeats an earlier one."""
    for n in range(count):
        base = n - 1 if n % REPOST_EVERY == REPOST_EVERY - 1 else n
        company = f"Company {base % COMPANY_COUNT:04d} Ltd"
        role = f"{LEVELS[base // 7 % len(LEVELS)]}{ROLES[base // 3 % len(ROLES)]}"
        city = CITIES[base // 5 % len(CITIES)]
        stack = STACKS[base // 11 % len(STACKS)]
        domain, team = DOMAINS[base // 13 % len(DOMAINS)], TEAMS[base // 17 % len(TEAMS)]
        description = (
            f"{company} is hiring a {role} in {city} for {domain} on the {team} team. "
            f"Our stack is {stack}. Reference {base}. "
            "You will design, build and run models in production with a small team, work with "
            "stakeholders on requirements, and own the quality of what ships. "
            f"Salary £{40 + base % 8 * 5},000 to £{60 + base % 8 * 5},000 per year. Hybrid working."
        )
        source = SOURCES[n % len(SOURCES)]
        posting = {
            "source": source,
            "source_job_id": f"{source}-{n}",
            "fetched_at": (FETCHED_AT + timedelta(seconds=n)).isoformat(),
            "source_url": f"https://example.com/{source}/{n}",
            "title": role,
            "company_name": company,
            "location_raw": city,
            "description": description,
        }
        yield {
            "run_id": PERF_RUN_ID,
            "source": source,
            "source_job_id": posting["source_job_id"],
            "fetched_at": FETCHED_AT + timedelta(seconds=n),
            "retain_until": FETCHED_AT + timedelta(days=90),
            "payload": posting,
        }


def load_raw(engine: Engine, count: int) -> None:
    """Create the schema and bulk-insert `count` synthetic raw postings (not timed)."""
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id=PERF_RUN_ID, started_at=FETCHED_AT, status="ok"))
        chunk: list[dict[str, Any]] = []
        for row in synthetic_rows(count):
            chunk.append(row)
            if len(chunk) == CHUNK:
                conn.execute(insert(raw_posting), chunk)
                chunk = []
        if chunk:
            conn.execute(insert(raw_posting), chunk)


def _timed_stages(conn: Connection, settings: Settings, clock: Clock) -> tuple[StageSeconds, int]:
    """The offline rebuild from raw, stage by stage, in one transaction like `process_offline`."""
    start = clock()
    clear_layer(conn, Layer.CLEAN)
    rebuild_clean_from_raw(conn, description_max_chars=settings.description_max_chars)
    normalised = clock()
    merged = run_dedup(conn, settings.dedup).merged
    deduped = clock()
    enrich_pending(conn, settings.salary)
    done = clock()
    return StageSeconds(
        normalise=normalised - start, dedup=deduped - normalised, enrich=done - deduped
    ), merged


def measure_load(
    count: int, settings: Settings | None = None, clock: Clock = time.perf_counter
) -> PerfReport:
    """Load `count` synthetic postings, time the offline rebuild and the fixed queries."""
    base = settings or Settings(_env_file=None)
    with tempfile.TemporaryDirectory(prefix="odyssean-perf-") as tmp:
        engine = create_db_engine(
            base.model_copy(update={"data_dir": Path(tmp), "database_url": None})
        )
        try:
            load_raw(engine, count)
            with engine.begin() as conn:
                stages, merged = _timed_stages(conn, base, clock)
                clean = conn.execute(select(func.count()).select_from(job)).scalar_one()
            queries = time_queries(engine, clock)
        finally:
            engine.dispose()
    budget = reprocess_budget_seconds(count)
    return PerfReport(
        jobs_loaded=count,
        jobs_clean=clean,
        merged=merged,
        stage_seconds=stages,
        reprocess_seconds=stages.total,
        budget_seconds=budget,
        within_budget=stages.total <= budget,
        query_p95_ms=percentile(queries, 95),
        snapshot_build="not measured: `snapshot build` is a stub until T68",
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Measure NFR-1 on a synthetic load.")
    parser.add_argument("--jobs", type=int, default=SNAPSHOT_JOBS)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    report = measure_load(args.jobs)
    text = report.model_dump_json(indent=2)
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text)  # noqa: T201 - a command-line entry point
    return 0 if report.within_budget else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
