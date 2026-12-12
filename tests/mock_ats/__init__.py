"""Localhost mock ATS server and form catalogue for the assisted-apply tests (SPEC-003 FR-32)."""

from mock_ats.guard import (
    NonLocalRequestError,
    assert_localhost_only,
    is_localhost_url,
    is_real_ats_url,
)
from mock_ats.server import MockAtsServer, RequestEvent

__all__ = [
    "MockAtsServer",
    "NonLocalRequestError",
    "RequestEvent",
    "assert_localhost_only",
    "is_localhost_url",
    "is_real_ats_url",
]
