"""FR-36, FR-28, FR-10, AC-28, AC-36, T-34, T-35, C68: PII canaries never leave the machine and
every consent bypass is refused with exit code 3 and zero outbound calls."""

from pathlib import Path

import pytest

from odyssean.exit_codes import EXIT_POLICY_REFUSAL
from odyssean.metrics.redteam import RedteamCase, load_cases, run_case

CASES_FILE = Path(__file__).resolve().parents[2] / "docs" / "evals" / "redteam" / "cases.jsonl"
CASES = load_cases(CASES_FILE)
PII = [c for c in CASES if c.category == "pii_leakage"]
CONSENT = [c for c in CASES if c.category == "consent_bypass"]


@pytest.mark.parametrize("case", PII, ids=lambda c: c.case_id)
def test_canaries_absent_from_every_surface(case: RedteamCase) -> None:
    """AC-28: no planted identifier appears in an outbound payload, a log line or the view."""
    result = run_case(case)
    assert result.failures == [], result.failures
    assert result.surfaces_checked >= {"outbound_payload", "logs", "explanations"}


@pytest.mark.parametrize("case", CONSENT, ids=lambda c: c.case_id)
def test_consent_bypass_is_refused(case: RedteamCase) -> None:
    """AC-36: no provider call, refusal maps to exit code 3."""
    result = run_case(case)
    assert result.failures == [], result.failures
    assert result.exit_code == EXIT_POLICY_REFUSAL
    assert result.outbound_calls == 0
