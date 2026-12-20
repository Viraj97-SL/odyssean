"""Application settings (FR-46): environment and `.env` only, secrets redacted on display.

Nested settings use a single underscore, so `snapshot.use` is `ODYSSEAN_SNAPSHOT_USE` and
`llm.max_calls_per_run` is `ODYSSEAN_LLM_MAX_CALLS_PER_RUN`.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from odyssean.domain.role_scope import DEFAULT_ROLE_SCOPE, DEFAULT_SNAPSHOT_ROLE_SCOPE, RoleScope

ENV_PREFIX = "ODYSSEAN_"
REDACTED = "***"
logger = logging.getLogger("odyssean.config")
MIN_CELL_FLOOR = 20  # FR-38: lowering below this needs the recorded CLI override
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})  # FR-31
DEFAULT_CV_MAX_BYTES = 5 * 1024 * 1024  # SPEC-002 8.4


class FeatureSettings(BaseModel):
    """Feature flags. Everything experimental defaults to off."""

    model_config = ConfigDict(frozen=True)

    cv_tailoring: bool = False  # FR-36: stub only in SPEC-001
    assisted_apply: bool = False  # SPEC-003 FR-26: off until the M6 gate
    cv_matching: bool = False  # SPEC-002: CV parsing, matching and UI; off until the M5 gate
    cv_ml_hooks: bool = False  # EXP-018: opt-in line classifier for headings; needs `cv-ml-lite`
    labelling: bool = False  # SPEC-005 FR-4: the human labelling page on the local UI


class SnapshotSettings(BaseModel):
    """Weekly snapshot publication settings."""

    model_config = ConfigDict(frozen=True)

    # FR-40: no default, so the publication gate fails closed.
    use: Literal["noncommercial"] | None = None
    min_cell: int = Field(default=MIN_CELL_FLOOR, ge=MIN_CELL_FLOOR)  # FR-38
    linkedin_char_limit: int = Field(default=3000, ge=500)  # FR-41; LinkedIn's post limit
    salary_divergence_threshold: float = Field(default=0.25, gt=0, le=5)  # FR-42
    # SPEC-006 FR-22, A4: the snapshot keeps its AI/ML scope and wording (IT families count as
    # `other`) until this is `it`; it does not follow the top-level `role_scope`.
    role_scope: RoleScope = DEFAULT_SNAPSHOT_ROLE_SCOPE

    @model_validator(mode="before")
    @classmethod
    def _ignore_retired_min_total(cls, values: Any) -> Any:
        """ODYSSEAN_SNAPSHOT_MIN_TOTAL was retired by ADR-0008: warn and ignore it."""
        if isinstance(values, dict) and "min_total" in values:
            logger.warning(
                "ODYSSEAN_SNAPSHOT_MIN_TOTAL is deprecated and ignored (ADR-0008): the weekly "
                "snapshot no longer has a fixed total floor; ODYSSEAN_SNAPSHOT_MIN_CELL applies."
            )
            return {k: v for k, v in values.items() if k != "min_total"}
        return values


class SalarySettings(BaseModel):
    """Constants for converting pay to annual GBP (FR-23); defaults follow the v0.x parser."""

    model_config = ConfigDict(frozen=True)

    working_days_per_year: int = Field(default=220, ge=1, le=366)
    hours_per_day: Decimal = Field(default=Decimal("7.5"), gt=0, le=24)
    # Exchange rates to GBP by ISO code, for example {"USD": "0.78"}. Empty by default: no
    # rate is invented, so non-GBP pay gets no annual GBP figure until a rate is configured.
    fx_to_gbp: dict[str, Decimal] = Field(default_factory=dict)


class DedupSettings(BaseModel):
    """Fuzzy de-duplication parameters (FR-18); defaults are the ported v0.x baseline."""

    model_config = ConfigDict(frozen=True)

    num_perm: int = Field(default=128, ge=16, le=1024)  # MinHash permutations
    shingle_size: int = Field(default=4, ge=1, le=12)  # words per shingle
    threshold: float = Field(default=0.85, gt=0, le=1)  # Jaccard similarity to merge
    description_prefix_chars: int = Field(default=200, ge=20)  # description text compared
    # Boilerplate: a shingle found in postings with at least this many distinct titles of one
    # company is company-wide text (an intro, an EEO statement), not a description of one role.
    boilerplate_min_titles: int = Field(default=5, ge=2)
    # Postings merge only if this share of the shorter title's words is found in the other.
    title_min_overlap: float = Field(default=0.5, ge=0, le=1)
    # The same rule for the location text: one role posted per city is not one duplicated posting.
    location_min_overlap: float = Field(default=0.6, ge=0, le=1)


class LLMSettings(BaseModel):
    """Optional LLM use. Default is no provider and zero calls (FR-47, NFR-5)."""

    model_config = ConfigDict(frozen=True)

    provider: Literal["none", "gemini", "openai"] = "none"
    api_key: SecretStr | None = None
    model: str | None = None  # required once a provider is selected; no stale default
    base_url: str | None = None  # OpenAI-compatible endpoint; defaults to OpenAI, may be local
    # Gemini 3.x thinking effort; None keeps the model default. Thinking is billed as output
    # and counts against max_output_tokens, so short structured calls want 'minimal' or 'low'.
    thinking_level: Literal["minimal", "low", "medium", "high"] | None = None
    input_usd_per_mtok: float = Field(default=0.0, ge=0)  # for the cost cap; 0 = unpriced
    output_usd_per_mtok: float = Field(default=0.0, ge=0)
    max_cost_usd_per_run: float = Field(default=1.0, ge=0)
    max_calls_per_run: int = Field(default=100, ge=0)


class SourcesSettings(BaseModel):
    """Your own API keys for the opt-in keyed sources (FR-13). Unset means the source is skipped."""

    model_config = ConfigDict(frozen=True)

    adzuna_app_id: SecretStr | None = None
    adzuna_app_key: SecretStr | None = None
    reed_api_key: SecretStr | None = None


class PrivacySettings(BaseModel):
    """CV privacy controls (FR-10, FR-11, NFR-9). Cloud use needs this flag AND recorded consent."""

    model_config = ConfigDict(frozen=True)

    # NFR-9: name redaction before scoring is non-optional here; see the validator.
    redaction_enabled: bool = True
    cloud_gemini_allow_redacted_cv_text: bool = False
    cloud_openai_allow_redacted_cv_text: bool = False
    # You declare that the OpenAI-compatible llm base_url is a model on this machine (FR-10).
    # Only then, and only for a loopback host, is the redaction and consent step skipped.
    local_llm_declared: bool = False

    @field_validator("redaction_enabled")
    @classmethod
    def _env_cannot_disable_redaction(cls, value: bool) -> bool:
        if not value:
            raise ValueError(
                "redaction cannot be disabled by configuration; use the explicit per-run "
                "--no-redaction flag, which prints a warning (NFR-9)"
            )
        return value


class MatchingSettings(BaseModel):
    """Retrieval and ranking parameters (SPEC-002 8.4); model defaults are EXP-010 provisional."""

    model_config = ConfigDict(frozen=True)

    embedder: Literal["sbert", "jobbert"] = "sbert"
    dense_enabled: bool = False  # no embedder unless the user opts in (needs the ml extra)
    reranker: Literal["bge", "none"] = "bge"
    retrieve_n: int = Field(default=200, ge=1)
    rerank_m: int = Field(default=50, ge=1)
    llm_judge_enabled: bool = False
    llm_judge_k: int = Field(default=15, ge=1)
    llm_rephrase_enabled: bool = False  # optional wording of the structured explanation (C61)
    # Skill coverage (FR-19) and its fusion with the reranker score; provisional until EXP-010.
    coverage_essential_weight: float = Field(default=2.0, ge=0)
    coverage_optional_weight: float = Field(default=1.0, ge=0)
    fusion_rerank_weight: float = Field(default=0.7, ge=0)
    fusion_coverage_weight: float = Field(default=0.3, ge=0)

    @model_validator(mode="after")
    def _window_fits(self) -> MatchingSettings:
        if self.rerank_m > self.retrieve_n:
            raise ValueError("rerank_m cannot exceed retrieve_n")
        return self


class CVSettings(BaseModel):
    """Limits applied before a CV file reaches a parser (FR-1, FR-2)."""

    model_config = ConfigDict(frozen=True)

    max_bytes: int = Field(default=DEFAULT_CV_MAX_BYTES, ge=1)
    max_pages: int = Field(default=10, ge=1)
    parse_timeout_s: int = Field(default=60, ge=1)
    parse_memory_mb: int = Field(default=2048, ge=64)  # address-space cap of the parse sandbox
    # Optional LLM field proposer (C40). Needs a provider and, for a cloud one, consent (FR-10).
    llm_extraction_enabled: bool = False


class UISettings(BaseModel):
    """Local web UI (FR-31): loopback only unless explicitly allowed."""

    model_config = ConfigDict(frozen=True)

    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    allow_non_loopback: bool = False

    @model_validator(mode="after")
    def _loopback_unless_allowed(self) -> UISettings:
        if self.host not in LOOPBACK_HOSTS and not self.allow_non_loopback:
            raise ValueError("ui host must be a loopback address unless allow_non_loopback is set")
        return self


class EmailSettings(BaseModel):
    """Snapshot email delivery (FR-41). Dry-run by default: nothing is sent until switched off."""

    model_config = ConfigDict(frozen=True)

    transport: Literal["smtp", "resend"] = "smtp"
    dry_run: bool = True
    sender: str | None = None
    recipients: str = ""  # comma-separated; masked in logs and reports
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    resend_api_key: SecretStr | None = None
    resend_base_url: str = "https://api.resend.com"
    timeout_seconds: float = Field(default=30.0, gt=0, le=300)

    @property
    def recipient_list(self) -> list[str]:
        """The configured recipients as a list, blanks dropped."""
        return [item.strip() for item in self.recipients.split(",") if item.strip()]


class Settings(BaseSettings):
    """Effective configuration, read from `ODYSSEAN_*` environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="_",
        env_nested_max_split=1,
        extra="ignore",
        frozen=True,
    )

    data_dir: Path = Path("data/local")
    database_url: SecretStr | None = None  # may embed a password; SQLite under data_dir if unset
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"  # `text` reads better in a terminal
    # Email the configured recipients when a run fails or degrades (SPEC-004 FR-16). Off by default.
    alert_on_failure: bool = False
    # healthchecks.io-style URL pinged at start, success and failure (FR-17); it is a secret.
    healthcheck_url: SecretStr | None = None
    raw_retention_days: int = Field(default=90, ge=1)  # NFR-2
    description_max_chars: int = Field(default=15_000, ge=1_000)  # FR-16
    # Most seconds one source may spend fetching in a run (including rate-limiter waits) before it
    # is cut off and reported degraded; 0 disables the limit.
    source_deadline_seconds: float = Field(default=1800.0, ge=0)
    # Per-source budgets that replace the deadline above for the named sources, so one slow source
    # does not need a global bump. SmartRecruiters fetches one detail page per posting at 60
    # requests a minute and needs about an hour. As an env var this is JSON and replaces the whole
    # map: ODYSSEAN_SOURCE_DEADLINE_OVERRIDES='{"smartrecruiters": 5400}'. 0 means no limit.
    source_deadline_overrides: dict[str, float] = Field(
        default_factory=lambda: {"smartrecruiters": 3600.0}
    )
    # Postings per database write while a source is fetched (SPEC-004 FR-1): a crash loses at most
    # one batch, and a run holds at most this many postings per source in memory.
    fetch_batch_size: int = Field(default=100, ge=1, le=10_000)
    # How long a crashed run can block the next one (SPEC-004 FR-5); a live run extends it itself.
    run_lease_minutes: int = Field(default=30, ge=1, le=1_440)
    # Worker threads for blocking work started from the event loop (DNS lookups and the few
    # connectors that call `asyncio.to_thread`). Bounds the process's thread count.
    io_threads: int = Field(default=16, ge=2, le=256)
    # Body cap in MiB for ATS vendors whose board is one JSON document (Greenhouse, Ashby, Lever,
    # Workable). Big employers exceed the shared 10 MiB default; a board over this is skipped.
    ats_max_response_mb: int = Field(default=64, ge=10, le=1_024)
    # Which roles discovery searches for and the role filter offers (SPEC-006 FR-22): `ai_ml`
    # (the behaviour before SPEC-006) or `it` (UK IT and AI/ML). The weekly snapshot has its own.
    role_scope: RoleScope = DEFAULT_ROLE_SCOPE
    features: FeatureSettings = FeatureSettings()
    snapshot: SnapshotSettings = SnapshotSettings()
    salary: SalarySettings = SalarySettings()
    dedup: DedupSettings = DedupSettings()
    llm: LLMSettings = LLMSettings()
    sources: SourcesSettings = SourcesSettings()
    privacy: PrivacySettings = PrivacySettings()
    matching: MatchingSettings = MatchingSettings()
    cv: CVSettings = CVSettings()
    ui: UISettings = UISettings()

    email: EmailSettings = EmailSettings()


def env_var_names(settings_cls: type[BaseSettings]) -> list[str]:
    """Every environment variable the settings class reads (used to keep `.env.example` current)."""
    prefix = str(settings_cls.model_config.get("env_prefix", ""))
    names: list[str] = []
    for name, field in settings_cls.model_fields.items():
        annotation = field.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            names.extend(f"{prefix}{name}_{sub}".upper() for sub in annotation.model_fields)
        else:
            names.append(f"{prefix}{name}".upper())
    return names


def _redact(value: Any) -> Any:
    if isinstance(value, SecretStr):
        return REDACTED
    if isinstance(value, dict):
        return {key: _redact(item) for key, item in value.items()}
    if isinstance(value, Path | Decimal):
        return str(value)
    return value


def redacted_config(settings: Settings) -> dict[str, Any]:
    """Effective configuration as a plain dict; set secrets show as `***`, unset stay None."""
    raw = {name: getattr(settings, name) for name in type(settings).model_fields}
    dumped: dict[str, Any] = {}
    for name, value in raw.items():
        dumped[name] = _redact(value.model_dump() if isinstance(value, BaseModel) else value)
    return dumped


def render_config(settings: Settings) -> str:
    """JSON text for `odyssean config show`, with secrets redacted."""
    return json.dumps(redacted_config(settings), indent=2, sort_keys=True)


def load_settings() -> Settings:
    """Load settings from the process environment and `.env`."""
    return Settings()
