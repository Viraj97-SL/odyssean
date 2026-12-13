"""The synthetic apply profile lives in `odyssean.metrics.apply_profile` (shared with
`odyssean metrics apply-map`, FR-29); re-exported for the tests."""

from odyssean.metrics.apply_profile import (
    expected_mapping,
    fixture_truth_files,
    is_known_profile_key,
    synthetic_apply_profile,
    synthetic_candidate_profile,
)

__all__ = [
    "expected_mapping",
    "fixture_truth_files",
    "is_known_profile_key",
    "synthetic_apply_profile",
    "synthetic_candidate_profile",
]
