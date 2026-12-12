"""FR-40 (AC-40), NFR-8: publication x snapshot.use eligibility; unset fails closed."""

from datetime import date

import pytest

from odyssean.snapshot.gate import (
    ExclusionReason,
    GateDecision,
    PublicationRefusedError,
    evaluate_gate,
)
from snapshot_helpers import TODAY, source_policy

GH = source_policy("greenhouse")
ADZUNA = source_policy("adzuna", "aggregate_noncommercial")
NEVER = source_policy("secret", "never", attribution="")


def _reasons(decision: GateDecision) -> dict[str, ExclusionReason]:
    return decision.reasons()


def test_use_unset_fails_closed_for_noncommercial() -> None:
    """AC-40: with snapshot.use unset, Adzuna is excluded and the reason is recorded."""
    decision = evaluate_gate([GH, ADZUNA], use=None, today=TODAY)
    assert decision.eligible == ("greenhouse",)
    assert _reasons(decision) == {"adzuna": ExclusionReason.USE_NOT_SET}
    assert decision.use is None


def test_noncommercial_use_includes_noncommercial_sources() -> None:
    decision = evaluate_gate([GH, ADZUNA], use="noncommercial", today=TODAY)
    assert decision.eligible == ("adzuna", "greenhouse")
    assert decision.excluded == ()
    assert decision.use == "noncommercial"


def test_never_is_never_eligible() -> None:
    decision = evaluate_gate([GH, NEVER], use="noncommercial", today=TODAY)
    assert _reasons(decision) == {"secret": ExclusionReason.PUBLICATION_NEVER}


def test_empty_attribution_excludes_source() -> None:
    blank = source_policy("blank").model_copy(update={"attribution": "  "})
    decision = evaluate_gate([GH, blank], use="noncommercial", today=TODAY)
    assert _reasons(decision) == {"blank": ExclusionReason.ATTRIBUTION_EMPTY}


def test_overdue_tos_review_blocks_source() -> None:
    """NFR-8: a review older than 92 days blocks publication, even for aggregate_ok."""
    stale = source_policy("stale", tos_reviewed_on=date(2026, 9, 1))
    decision = evaluate_gate([GH, stale], use="noncommercial", today=TODAY)
    assert _reasons(decision) == {"stale": ExclusionReason.TOS_REVIEW_OVERDUE}


def test_review_exactly_at_limit_is_still_valid() -> None:
    edge = source_policy("edge", tos_reviewed_on=date(2026, 9, 11))  # 92 days before TODAY
    assert evaluate_gate([edge], use=None, today=TODAY).eligible == ("edge",)


def test_forced_ineligible_source_is_refused() -> None:
    """AC-40: naming an ineligible source in --sources refuses the run (exit 3)."""
    with pytest.raises(PublicationRefusedError) as info:
        evaluate_gate([GH, NEVER], use=None, today=TODAY, requested=["secret"])
    assert info.value.exit_code == 3
    assert info.value.reasons == {"secret": ExclusionReason.PUBLICATION_NEVER}


def test_forced_unknown_source_is_refused() -> None:
    with pytest.raises(PublicationRefusedError) as info:
        evaluate_gate([GH], use=None, today=TODAY, requested=["nope"])
    assert info.value.reasons == {"nope": ExclusionReason.UNKNOWN_SOURCE}


def test_requested_eligible_subset_limits_the_run() -> None:
    decision = evaluate_gate([GH, ADZUNA], use="noncommercial", today=TODAY, requested=["adzuna"])
    assert decision.eligible == ("adzuna",)
    assert decision.excluded == ()


def test_use_values_other_than_noncommercial_rejected_by_type() -> None:
    with pytest.raises(ValueError, match="noncommercial"):
        evaluate_gate([GH], use="commercial", today=TODAY)


def test_refusal_exit_code_matches_cli_constant() -> None:
    from odyssean.cli.exit_codes import EXIT_POLICY_REFUSAL

    assert PublicationRefusedError.exit_code == EXIT_POLICY_REFUSAL
