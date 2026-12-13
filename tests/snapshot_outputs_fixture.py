"""A synthetic, well-populated snapshot for the chart, validation and render tests."""

from __future__ import annotations

from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.attribution import SnapshotNotes, build_notes
from odyssean.snapshot.models import SnapshotData
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.rows import PostingRow
from snapshot_helpers import WEEK, posting_row, source_policy

GH = source_policy("greenhouse", attribution="Job data from public Greenhouse job boards")
ADZUNA = source_policy(
    "adzuna", "aggregate_noncommercial", attribution="Jobs data provided by Adzuna"
)
FAMILIES = ("ml_engineer", "data_scientist", "ai_engineer")


def synthetic_rows(per_week: int = 120, weeks: int = 8) -> list[PostingRow]:
    rows: list[PostingRow] = []
    for offset in range(weeks):
        for i in range(per_week + offset * 3):
            rows.append(
                posting_row(
                    source="greenhouse" if i % 3 else "adzuna",
                    role_family=FAMILIES[i % 3],
                    seniority=("junior", "mid", "senior")[i % 3],
                    work_model=("hybrid", "remote", "onsite")[i % 3],
                    location="London" if i % 4 else "Rest of UK",
                    skills=frozenset({"Python", "SQL"} | ({"PyTorch"} if i % 2 else set())),
                    salary_gbp=60_000.0 + (i % 5) * 5_000 + offset * 100,
                    licensed_sponsor=i % 5 == 0,
                    offers_sponsorship=i % 7 == 0,
                    week_offset=offset,
                    company_norm=f"co{i % 4}",
                    company_name=f"Company {i % 4}",
                )
            )
    return rows


def synthetic_data(rows: list[PostingRow] | None = None) -> tuple[SnapshotData, SnapshotNotes]:
    data = build_snapshot_data(
        rows if rows is not None else synthetic_rows(),
        SnapshotParams(week=WEEK, source_names={"greenhouse": "Greenhouse", "adzuna": "Adzuna"}),
    )
    counts = {"greenhouse": 80, "adzuna": 40}
    return data, build_notes(data, included=[GH, ADZUNA], source_counts=counts)
