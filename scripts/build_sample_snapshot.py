"""Build the documentation sample snapshot from synthetic postings (no real job data).

Writes charts, email and LinkedIn text through the same `publish` path the CLI uses, into
`docs/assets/sample-snapshot/`. Every figure is generated from a fixed seed and the source
attribution says so, so the images cannot be mistaken for real market data.

Usage: uv run python scripts/build_sample_snapshot.py [output-dir]
"""

from __future__ import annotations

import random
import shutil
import sys
from datetime import date
from pathlib import Path

from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.attribution import build_notes
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.publish import PublishLimits, publish
from odyssean.snapshot.rows import PostingRow

WEEK = "2026-W50"
SEED = 20261212
WEEKS = 10
FAMILIES = (("ml_engineer", 0.34), ("data_scientist", 0.26), ("ai_engineer", 0.24), ("mlops", 0.16))
SENIORITY = (("junior", 0.2), ("mid", 0.4), ("senior", 0.4))
WORK = (("hybrid", 0.55), ("remote", 0.25), ("onsite", 0.2))
SKILLS = (("Python", 0.8), ("PyTorch", 0.4), ("SQL", 0.45), ("AWS", 0.3), ("LLMs", 0.25))
BASE_PAY = {"ml_engineer": 78_000, "data_scientist": 65_000, "ai_engineer": 82_000, "mlops": 72_000}
SOURCES = (("sample_ats", 0.7), ("sample_board", 0.3))
NEW_SHARE = 0.3  # share of each week's open roles that first appeared that week
SAMPLE_ATTRIBUTION = "Synthetic sample data, not real job postings"
OUT_DEFAULT = Path(__file__).resolve().parents[1] / "docs" / "assets" / "sample-snapshot"
KEEP_CHARTS = ("headline_portrait", "role_family_portrait", "salary_portrait", "volume_portrait")


def _pick(rng: random.Random, options: tuple[tuple[str, float], ...]) -> str:
    return rng.choices([o for o, _ in options], [w for _, w in options])[0]


def _rows(rng: random.Random) -> list[PostingRow]:
    rows: list[PostingRow] = []
    for offset in range(WEEKS):
        for _ in range(int(rng.gauss(260, 12)) - offset * 4):
            family = _pick(rng, FAMILIES)
            rows.append(
                PostingRow(
                    source=_pick(rng, SOURCES),
                    company_norm=f"company{rng.randrange(12)}",
                    company_name=f"Example Co {rng.randrange(12)}",
                    is_agency=False,
                    role_family=family,
                    seniority=_pick(rng, SENIORITY),
                    work_model=_pick(rng, WORK),
                    location="London" if rng.random() < 0.6 else "Rest of UK",
                    skills=frozenset(s for s, p in SKILLS if rng.random() < p),
                    salary_gbp=round(rng.gauss(BASE_PAY[family], 9_000), -3)
                    if rng.random() < 0.6
                    else None,
                    licensed_sponsor=rng.random() < 0.25,
                    offers_sponsorship=rng.random() < 0.15 if rng.random() < 0.5 else None,
                    week_offset=offset,
                    is_new=rng.random() < NEW_SHARE,
                )
            )
    return rows


def _policy(source_id: str, name: str) -> SourcePolicy:
    return SourcePolicy(
        source_id=source_id,
        display_name=name,
        tier=SourceTier.DEFAULT_ON,
        tos_url="https://example.com/terms",
        tos_reviewed_on=date(2026, 12, 12),
        rate_limit=RateLimit(requests_per_minute=60),
        publication=Publication.AGGREGATE_OK,
        attribution=SAMPLE_ATTRIBUTION,
        checks_robots_txt=False,
    )


def main(out: Path) -> None:
    rows = _rows(random.Random(SEED))  # noqa: S311  (synthetic sample, not security)
    names = {"sample_ats": "Sample ATS feed", "sample_board": "Sample job board"}
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK, source_names=names))
    counts = {s: sum(1 for r in rows if r.source == s and r.week_offset == 0) for s in names}
    notes = build_notes(
        data,
        included=[_policy(s, n) for s, n in names.items()],
        source_counts=counts,
    )
    staging = out.parent / ".sample-staging"
    shutil.rmtree(staging, ignore_errors=True)
    publish(data, notes, PublishLimits(3000, 0.25), staging)
    shutil.rmtree(out, ignore_errors=True)
    (out / "charts").mkdir(parents=True)
    for name in ("email.html", "email.txt", "linkedin.txt"):
        shutil.copy(staging / name, out / name)
    for chart in KEEP_CHARTS:
        shutil.copy(staging / "charts" / f"{chart}.png", out / "charts" / f"{chart}.png")
    shutil.rmtree(staging)
    sys.stdout.write(f"sample snapshot written to {out}\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT_DEFAULT)
