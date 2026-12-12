"""FR-22 (AC-22): explicit stage status, degradation, and the zero-candidates message."""

import pytest
from pydantic import ValidationError

from atalanta.match.status import (
    RunStatus,
    StageReport,
    StageStatus,
    failed,
    ok,
    skipped,
    unavailable,
    zero_after_filters_message,
)


def test_reranker_missing_marks_degraded() -> None:
    """AC-22: a missing reranker degrades the run with the reason 'reranker unavailable'."""
    run = RunStatus().with_stage(ok("filter")).with_stage(unavailable("rerank", "reranker"))
    assert run.stage("rerank").status is StageStatus.DEGRADED
    assert run.stage("rerank").reason == "reranker unavailable"
    assert run.result_status is StageStatus.DEGRADED
    assert run.degraded_reasons == ("reranker unavailable",)


def test_all_ok_run_is_ok() -> None:
    run = RunStatus().with_stage(ok("filter")).with_stage(ok("rerank"))
    assert run.result_status is StageStatus.OK
    assert run.degraded_reasons == ()


def test_skipped_counts_as_ok_but_failed_degrades_results() -> None:
    assert RunStatus().with_stage(skipped("judge", "llm judge disabled")).result_status is (
        StageStatus.OK
    )
    run = RunStatus().with_stage(failed("embed", RuntimeError("secret cv text")))
    assert run.result_status is StageStatus.DEGRADED
    assert run.stage("embed").reason == "embed failed (RuntimeError)"
    assert "secret" not in str(run)


def test_non_ok_status_requires_reason() -> None:
    with pytest.raises(ValidationError):
        StageReport(stage="x", status=StageStatus.DEGRADED)


def test_stage_order_kept_and_replacement() -> None:
    run = RunStatus().with_stage(ok("a")).with_stage(ok("b")).with_stage(skipped("a", "later"))
    assert [s.stage for s in run.stages] == ["a", "b"]
    assert run.stage("a").status is StageStatus.SKIPPED


def test_zero_after_filters_message() -> None:
    """AC-22: empty set is reported with counts per filter, not as a failure."""
    message = zero_after_filters_message({"salary": 3, "location": 12})
    assert message == "no matches after filters (12 removed by location, 3 removed by salary)"


def test_zero_message_without_filters() -> None:
    assert zero_after_filters_message({}) == "no matches: no candidate jobs are available"
