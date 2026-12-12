"""FR-3: typed connector errors share one base and carry structured context."""

import pytest

from atalanta.domain.errors import (
    AtalantaError,
    ConnectorError,
    ParseError,
    PolicyViolation,
    RateLimited,
    SourceUnavailable,
)

ALL_ERRORS = [SourceUnavailable, RateLimited, PolicyViolation, ParseError]


def test_error_hierarchy() -> None:
    """Every typed error is a ConnectorError and an AtalantaError; none is a bare Exception."""
    assert issubclass(ConnectorError, AtalantaError)
    for error_type in ALL_ERRORS:
        assert issubclass(error_type, ConnectorError)
    assert len({*ALL_ERRORS}) == 4


@pytest.mark.parametrize("error_type", ALL_ERRORS)
def test_errors_carry_source_and_message(error_type: type[ConnectorError]) -> None:
    error = error_type("boom", source="greenhouse")
    assert error.source == "greenhouse"
    assert "boom" in str(error)
    assert "greenhouse" in str(error)


def test_source_unavailable_records_status() -> None:
    """AC-3: a 503 maps to SourceUnavailable with the status preserved for the run report."""
    error = SourceUnavailable("HTTP 503", source="lever", status_code=503)
    assert error.status_code == 503


def test_rate_limited_records_retry_after() -> None:
    assert RateLimited("slow down", source="adzuna", retry_after=30.0).retry_after == 30.0
    assert RateLimited("slow down", source="adzuna").retry_after is None


def test_errors_can_be_caught_by_base() -> None:
    with pytest.raises(ConnectorError):
        raise ParseError("bad json", source="ashby")
