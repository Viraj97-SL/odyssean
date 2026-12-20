"""Canonical `Job` (schema_version 1, SPEC-001 section 8.1).

Personal-fit fields (match scores, CV variant, tailoring) are deliberately absent.
"""

from __future__ import annotations

import re
from datetime import UTC
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Final, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

SCHEMA_VERSION = 1
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class WorkModel(StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class EmploymentType(StrEnum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    INTERNSHIP = "internship"
    UNKNOWN = "unknown"


class SalaryPeriod(StrEnum):
    YEAR = "year"
    DAY = "day"
    HOUR = "hour"
    MONTH = "month"
    UNKNOWN = "unknown"


class SalarySource(StrEnum):
    STRUCTURED = "structured"
    TEXT = "text"
    NONE = "none"


class RoleFamily(StrEnum):
    ML_ENGINEER = "ml_engineer"
    DATA_SCIENTIST = "data_scientist"
    AI_ENGINEER = "ai_engineer"
    DATA_ENGINEER = "data_engineer"
    RESEARCH = "research"
    MLOPS = "mlops"
    ANALYST = "analyst"
    # IT families beyond AI/ML (SPEC-006 FR-20). Values fit the 32-character column.
    SOFTWARE_ENGINEER = "software_engineer"
    FRONTEND_ENGINEER = "frontend_engineer"
    BACKEND_ENGINEER = "backend_engineer"
    MOBILE_ENGINEER = "mobile_engineer"
    DEVOPS_SRE = "devops_sre"
    CLOUD_INFRASTRUCTURE = "cloud_infrastructure"
    NETWORK_ENGINEER = "network_engineer"
    SECURITY_ENGINEER = "security_engineer"
    QA_TEST_ENGINEER = "qa_test_engineer"
    IT_SUPPORT = "it_support"
    SYSTEMS_ADMINISTRATOR = "systems_administrator"
    DATABASE_ADMINISTRATOR = "database_administrator"
    SOLUTIONS_ARCHITECT = "solutions_architect"
    TECHNICAL_MANAGER = "technical_manager"
    UX_UI_DESIGNER = "ux_ui_designer"
    OTHER = "other"


AI_ML_ROLE_FAMILIES: Final = frozenset(
    {
        RoleFamily.ML_ENGINEER,
        RoleFamily.DATA_SCIENTIST,
        RoleFamily.AI_ENGINEER,
        RoleFamily.DATA_ENGINEER,
        RoleFamily.RESEARCH,
        RoleFamily.MLOPS,
        RoleFamily.ANALYST,
    }
)


# The original eight values, in their original order: what rubric v1 labels may hold.
AI_ML_TAXONOMY: Final = (
    RoleFamily.ML_ENGINEER,
    RoleFamily.DATA_SCIENTIST,
    RoleFamily.AI_ENGINEER,
    RoleFamily.DATA_ENGINEER,
    RoleFamily.RESEARCH,
    RoleFamily.MLOPS,
    RoleFamily.ANALYST,
    RoleFamily.OTHER,
)


def to_ai_ml_taxonomy(family: RoleFamily) -> RoleFamily:
    """The family in the original eight-value taxonomy: an IT family reads as `other`.

    The human-labelled sets (rubric v1) and the experiments frozen on them use that taxonomy, so
    they keep scoring the same predictions after SPEC-006 widened the classifier.
    """
    return family if family in AI_ML_ROLE_FAMILIES else RoleFamily.OTHER


class Seniority(StrEnum):
    INTERN = "intern"
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    LEAD_PLUS = "lead_plus"
    UNKNOWN = "unknown"


def _collapse_whitespace(value: str) -> str:
    return " ".join(value.split())


def _non_blank(value: str) -> str:
    collapsed = _collapse_whitespace(value)
    if not collapsed:
        raise ValueError("must not be blank")
    return collapsed


NonBlank = Annotated[str, AfterValidator(_non_blank)]
NonNegativeDecimal = Annotated[Decimal, Field(ge=0)]


class Skill(BaseModel):
    """A skill mention with an optional ESCO concept (FR-26)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: NonBlank
    alias: str | None = None
    esco_uri: str | None = None


class Job(BaseModel):
    """One normalised, PII-stripped job posting."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: NonBlank
    source: NonBlank
    source_job_id: NonBlank
    source_url: HttpUrl
    apply_url: HttpUrl | None = None
    title: NonBlank
    company_name: NonBlank
    company_norm: NonBlank
    employer_id: str | None = None
    location_raw: str
    city: str | None = None
    region: str | None = None
    country: str | None = None
    work_model: WorkModel
    employment_type: EmploymentType
    description_text: str  # cleaned, PII-stripped, capped; never published
    truncated: bool
    description_hash: NonBlank
    salary_min: NonNegativeDecimal | None = None
    salary_max: NonNegativeDecimal | None = None
    salary_currency: str | None = None
    salary_period: SalaryPeriod | None = None
    salary_annual_gbp_min: NonNegativeDecimal | None = None
    salary_annual_gbp_max: NonNegativeDecimal | None = None
    salary_source: SalarySource
    posted_at: AwareDatetime | None = None
    first_seen_at: AwareDatetime
    last_seen_at: AwareDatetime
    closed_at: AwareDatetime | None = None
    role_family: RoleFamily
    seniority: Seniority
    skills: list[Skill] = Field(default_factory=list)
    employer_is_licensed_sponsor: bool | None = None
    offers_sponsorship: bool | None = None
    citizens_only: bool | None = None
    is_agency: bool = False
    dedup_cluster_id: NonBlank
    is_canonical: bool
    enrichment_version: NonBlank
    provenance: dict[str, Any]
    pii_stripped: bool
    schema_version: int = SCHEMA_VERSION

    @field_validator("posted_at", "first_seen_at", "last_seen_at", "closed_at")
    @classmethod
    def _to_utc(cls, value: Any) -> Any:
        return value.astimezone(UTC) if value is not None else None

    @field_validator("salary_currency")
    @classmethod
    def _iso_currency(cls, value: str | None) -> str | None:
        if value is not None and not _CURRENCY.match(value):
            raise ValueError("salary_currency must be an ISO 4217 code such as GBP")
        return value

    @model_validator(mode="after")
    def _check_invariants(self) -> Self:
        if not self.pii_stripped:
            raise ValueError("pii_stripped must be true before a job can be persisted")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version {self.schema_version}")
        self._check_range(self.salary_min, self.salary_max, "salary")
        self._check_range(self.salary_annual_gbp_min, self.salary_annual_gbp_max, "annual salary")
        return self

    @staticmethod
    def _check_range(low: Decimal | None, high: Decimal | None, label: str) -> None:
        if low is not None and high is not None and low > high:
            raise ValueError(f"{label} minimum exceeds maximum")
