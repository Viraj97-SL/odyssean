"""FR-4 (AC-4), NFR-8: source policy validation and ToS-review staleness."""

from datetime import date, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from odyssean.domain.policy import (
    TOS_REVIEW_MAX_AGE_DAYS,
    Publication,
    RateLimit,
    SourcePolicy,
    SourceTier,
    tos_review_age_days,
    tos_review_is_stale,
)

TODAY = date(2026, 12, 12)


def _fields(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "source_id": "greenhouse",
        "display_name": "Greenhouse job boards",
        "tier": SourceTier.DEFAULT_ON,
        "tos_url": "https://example.com/terms",
        "tos_reviewed_on": TODAY - timedelta(days=10),
        "rate_limit": RateLimit(requests_per_minute=30),
        "publication": Publication.AGGREGATE_OK,
        "attribution": "Data from Greenhouse public job boards",
        "checks_robots_txt": False,
    }
    return {**base, **overrides}


def test_valid_policy_builds_with_defaults() -> None:
    policy = SourcePolicy(**_fields())
    assert policy.requires_credentials == []
    assert policy.personal_use_only is False
    assert policy.rate_limit.burst == 1
    assert policy.rate_limit.daily_quota is None


def test_registration_requires_valid_policy_missing_tos_url() -> None:
    """AC-4: a policy missing `tos_url` fails, and the error names the field."""
    fields = _fields()
    del fields["tos_url"]
    with pytest.raises(ValidationError, match="tos_url"):
        SourcePolicy(**fields)


def test_registration_requires_valid_policy_future_review_date() -> None:
    """AC-4: `tos_reviewed_on` in the future fails and the error names the field."""
    future = date.today() + timedelta(days=30)
    with pytest.raises(ValidationError, match="tos_reviewed_on"):
        SourcePolicy(**_fields(tos_reviewed_on=future))


def test_today_is_a_valid_review_date() -> None:
    SourcePolicy(**_fields(tos_reviewed_on=date.today()))


@pytest.mark.parametrize("attribution", ["", "   "])
def test_empty_attribution_rejected_unless_never(attribution: str) -> None:
    """FR-4: attribution is required for every publication value except `never`."""
    for publication in (Publication.AGGREGATE_OK, Publication.AGGREGATE_NONCOMMERCIAL):
        with pytest.raises(ValidationError, match="attribution"):
            SourcePolicy(**_fields(publication=publication, attribution=attribution))


def test_empty_attribution_allowed_for_never() -> None:
    policy = SourcePolicy(**_fields(publication=Publication.NEVER, attribution=""))
    assert policy.attribution == ""


def test_invalid_url_and_rate_limit_rejected() -> None:
    with pytest.raises(ValidationError, match="tos_url"):
        SourcePolicy(**_fields(tos_url="not a url"))
    with pytest.raises(ValidationError, match="requests_per_minute"):
        RateLimit(requests_per_minute=0)


@pytest.mark.parametrize("source_id", ["", "Has Space", "UPPER", "9lead"])
def test_source_id_must_be_snake_case(source_id: str) -> None:
    with pytest.raises(ValidationError, match="source_id"):
        SourcePolicy(**_fields(source_id=source_id))


def test_policy_is_frozen() -> None:
    policy = SourcePolicy(**_fields())
    with pytest.raises(ValidationError):
        policy.attribution = "changed"  # type: ignore[misc]  # runtime check of frozen


def test_stale_tos_review_warns() -> None:
    """NFR-8: a review older than 92 days is stale; exactly 92 days is not."""
    at_limit = SourcePolicy(
        **_fields(tos_reviewed_on=TODAY - timedelta(days=TOS_REVIEW_MAX_AGE_DAYS))
    )
    over = SourcePolicy(
        **_fields(tos_reviewed_on=TODAY - timedelta(days=TOS_REVIEW_MAX_AGE_DAYS + 1))
    )
    assert TOS_REVIEW_MAX_AGE_DAYS == 92
    assert tos_review_age_days(at_limit, today=TODAY) == 92
    assert not tos_review_is_stale(at_limit, today=TODAY)
    assert tos_review_is_stale(over, today=TODAY)
