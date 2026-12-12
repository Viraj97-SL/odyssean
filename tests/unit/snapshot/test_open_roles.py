"""ADR-0008 (FR-37 amended): the weekly base is open roles; new postings are a second figure."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Engine

from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.rows import count_rows_by_source, load_rows, open_week_offsets
from odyssean.snapshot.summary import build_sections, headline, withheld_titles
from snapshot_helpers import MONDAY, WEEK, many, seed_jobs


def _at(day: date, hour: int = 12) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def _offsets(first: date, last: date, closed: date | None, weeks: int = 4) -> list[int]:
    return open_week_offsets(
        _at(first),
        _at(last),
        _at(closed) if closed else None,
        current_monday=MONDAY,
        weeks=weeks,
    )


def test_open_through_every_week_until_closed() -> None:
    """Live at any point in a week counts: first seen 20 Nov, closed 8 Dec -> W47 to W50."""
    assert _offsets(date(2026, 11, 20), date(2026, 12, 6), date(2026, 12, 8), weeks=6) == [
        3,
        2,
        1,
        0,
    ]


def test_closed_before_week_start_is_not_open_that_week() -> None:
    assert _offsets(date(2026, 11, 20), date(2026, 11, 28), date(2026, 11, 29)) == [3, 2]


def test_closed_on_the_first_instant_of_the_week_is_still_open_in_it() -> None:
    closed = datetime(2026, 12, 7, tzinfo=UTC)
    got = open_week_offsets(
        _at(date(2026, 12, 1)), _at(date(2026, 12, 1)), closed, current_monday=MONDAY, weeks=2
    )
    assert got == [1, 0]


def test_first_seen_after_week_end_is_not_open_that_week() -> None:
    assert _offsets(date(2026, 12, 14), date(2026, 12, 14), None) == []


def test_never_closed_job_goes_stale_a_week_after_it_was_last_seen() -> None:
    """Search-window sources never close jobs (SEARCH_REASON); last_seen bounds their life."""
    assert _offsets(date(2026, 11, 10), date(2026, 11, 20), None, weeks=6) == [4, 3, 2]


def test_still_listed_job_is_open_in_the_current_week() -> None:
    assert _offsets(date(2026, 11, 10), date(2026, 12, 12), None, weeks=6) == [4, 3, 2, 1, 0]


@pytest.fixture
def seeded(db_engine: Engine) -> Engine:
    jobs: list[dict[str, object]] = [{} for _ in range(30)]  # first seen and posted this week
    jobs += [{"weeks_back": 1} for _ in range(25)]  # seen 2 Dec, last seen 2 Dec, never closed
    jobs += [
        {"weeks_back": 1, "last_seen": _at(date(2026, 12, 10)), "closed_at": _at(date(2026, 12, 8))}
        for _ in range(21)
    ]  # open into this week, closed on Tuesday
    jobs += [{"weeks_back": 3, "closed_at": _at(date(2026, 12, 4))} for _ in range(40)]  # gone
    jobs += [{"posted_at": _at(date(2026, 12, 8)), "seen": _at(date(2026, 12, 14))}]  # later
    seed_jobs(db_engine, jobs)
    return db_engine


def test_open_base_counts_postings_live_at_any_point_in_the_week(seeded: Engine) -> None:
    with seeded.connect() as conn:
        rows = load_rows(conn, current_monday=MONDAY, weeks=4, sources={"greenhouse"})
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK))
    assert data.n_postings == 30 + 25 + 21
    assert data.n_new == 30
    assert data.n_postings_prev_week == 25 + 21 + 40  # the 40 closed on 4 Dec were open in W49
    assert data.n_new_prev_week == 25 + 21


def test_rolling_salary_counts_each_posting_once(db_engine: Engine) -> None:
    jobs = [{"salary_min": 50_000, "salary_max": 50_000, "weeks_back": 1} for _ in range(25)]
    jobs += [{"salary_min": 90_000, "salary_max": 90_000} for _ in range(21)]
    seed_jobs(db_engine, jobs)
    with db_engine.connect() as conn:
        rows = load_rows(conn, current_monday=MONDAY, weeks=4, sources={"greenhouse"})
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK))
    assert data.salary_rolling is not None
    assert data.salary_rolling.n == 46  # the 25 older ones are open in two weeks, counted once


def test_source_row_counts_use_the_open_base(seeded: Engine) -> None:
    with seeded.connect() as conn:
        assert count_rows_by_source(conn, current_monday=MONDAY) == {"greenhouse": 76}


def test_new_figure_is_suppressed_under_the_cell_rule() -> None:
    rows = many(10, is_new=True) + many(25, is_new=False)
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK))
    assert data.n_postings == 35
    assert data.n_new is None  # only 10 are new: fewer than 20
    assert "new this week" not in headline(data)


def test_headline_states_open_roles_and_new_with_like_for_like_deltas() -> None:
    rows = many(60, is_new=True) + many(40, is_new=False)
    rows += many(50, week_offset=1, is_new=True) + many(25, week_offset=1, is_new=False)
    text = headline(build_snapshot_data(rows, SnapshotParams(week=WEEK)))
    assert "100 open UK AI and ML roles" in text
    assert "+33% on the week before (n=75)" in text  # open vs open
    assert "60 new this week" in text
    assert "+20% vs last week (n=50)" in text  # new vs new


def test_a_small_week_still_publishes_the_sections_that_clear() -> None:
    rows = many(25, salary_gbp=60_000.0, role_family="ml_engineer")
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK))
    keys = {s.key for s in build_sections(data)}
    assert {"pay", "roles"} <= keys
    assert "movers" not in keys


def test_sections_with_no_published_figure_are_left_out_and_listed_as_withheld() -> None:
    rows = many(25, seniority="mid") + many(3, seniority="senior")
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK))
    assert "sponsorship" not in {s.key for s in build_sections(data)}
    assert "Visa sponsorship" in withheld_titles(data)


def test_week_start_constant() -> None:
    assert MONDAY + timedelta(days=6) == date(2026, 12, 13)
