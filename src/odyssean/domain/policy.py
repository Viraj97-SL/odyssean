"""Source policy metadata every connector declares (FR-4, SPEC-001 8.2, ADR-0002)."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Final, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    PositiveInt,
    field_validator,
    model_validator,
)

TOS_REVIEW_MAX_AGE_DAYS: Final = 92  # NFR-8: roughly a quarter


class SourceTier(StrEnum):
    DEFAULT_ON = "default_on"
    OPT_IN = "opt_in"
    AVOID = "avoid"


class Publication(StrEnum):
    """May, and when may, the weekly snapshot use this source (ADR-0002)."""

    AGGREGATE_OK = "aggregate_ok"  # always eligible
    AGGREGATE_NONCOMMERCIAL = "aggregate_noncommercial"  # only if snapshot.use = noncommercial
    NEVER = "never"  # never published, even in aggregate


class RateLimit(BaseModel):
    model_config = ConfigDict(frozen=True)

    requests_per_minute: PositiveInt
    burst: PositiveInt = 1
    daily_quota: PositiveInt | None = None


class SourcePolicy(BaseModel):
    """Declared terms of use for one source. An invalid policy fails registration."""

    model_config = ConfigDict(frozen=True)

    source_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    display_name: str = Field(min_length=1)
    tier: SourceTier
    tos_url: HttpUrl
    tos_reviewed_on: date
    rate_limit: RateLimit
    publication: Publication
    attribution: str  # text required wherever the source is cited; may be empty only for NEVER
    requires_credentials: list[str] = Field(default_factory=list)  # env var names
    checks_robots_txt: bool  # true for HTML/RSS sources
    personal_use_only: bool = False
    uk_focused: bool = False  # postings are UK roles, so pay without a currency is read as GBP
    notes: str = ""

    @field_validator("tos_reviewed_on")
    @classmethod
    def _review_not_in_future(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("tos_reviewed_on must not be in the future")
        return value

    @model_validator(mode="after")
    def _attribution_required_unless_never(self) -> Self:
        if self.publication is not Publication.NEVER and not self.attribution.strip():
            raise ValueError("attribution must be non-empty unless publication is 'never'")
        return self


def tos_review_age_days(policy: SourcePolicy, *, today: date) -> int:
    """Days since the terms were last reviewed."""
    return (today - policy.tos_reviewed_on).days


def tos_review_is_stale(policy: SourcePolicy, *, today: date) -> bool:
    """True when the review is older than `TOS_REVIEW_MAX_AGE_DAYS` (NFR-8)."""
    return tos_review_age_days(policy, today=today) > TOS_REVIEW_MAX_AGE_DAYS
