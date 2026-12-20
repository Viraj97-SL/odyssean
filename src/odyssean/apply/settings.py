"""Apply settings (FR-1, FR-8, FR-19, FR-22): caps and allowlist come from the config file only.

These are deliberately not part of the env-driven `Settings` class: environment variables and CLI
flags cannot raise a cap or widen the allowlist (FR-8). The one env-driven switch is
`features.assisted_apply` (FR-26), which can only turn the feature on, not change its limits.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from odyssean.apply.hosts import (
    FLOOR_HOSTS,
    is_hard_blocked,
    is_valid_hostname,
    normalise_host,
)

__all__ = ["FLOOR_HOSTS", "ApplyMode", "ApplySettings", "load_apply_settings"]

# SPEC-006 section 3.1: who approves a plan and who presses Submit. `manual` is the user.
ApplyMode = Literal["manual", "auto"]

CONFIG_FILE: Final = Path("odyssean.toml")
ATS_NAMES: Final[tuple[str, ...]] = ("greenhouse", "lever", "ashby")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AdapterSettings(_Frozen):
    enabled: bool = True


class ApplyLLMSettings(_Frozen):
    max_calls_per_form: int = Field(default=10, ge=0)  # FR-19
    max_tokens_per_form: int = Field(default=20_000, ge=0)


class ApplyAuditSettings(_Frozen):
    store_plain_values: bool = False  # FR-22: hashes only unless opted in


def _default_adapters() -> dict[str, AdapterSettings]:
    return {name: AdapterSettings() for name in ATS_NAMES}


class ApplySettings(_Frozen):
    """Validated `[apply]` table. `allowlist` in the file lists additions to the floor."""

    allowlist_additions: tuple[str, ...] = Field(default=(), alias="allowlist")
    daily_cap: int = Field(default=5, ge=0)  # FR-8
    employer_cooldown_days: int = Field(default=7, ge=0)
    nav_min_interval_s: float = Field(default=1.0, ge=1.0)  # FR-8: at least one second
    unmapped_threshold: float = Field(default=0.30, ge=0.0, le=1.0)
    # SPEC-006 section 3.1: both default to manual, which is the SPEC-003 behaviour unchanged.
    approval_mode: ApplyMode = "manual"
    submit_mode: ApplyMode = "manual"
    # FR-18: the least time between two automatic submissions (only read in submit_mode auto).
    submit_min_interval_s: float = Field(default=60.0, ge=1.0)
    llm: ApplyLLMSettings = ApplyLLMSettings()
    audit: ApplyAuditSettings = ApplyAuditSettings()
    adapters: dict[str, AdapterSettings] = Field(default_factory=_default_adapters)
    screenshots: bool = False

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    @field_validator("allowlist_additions")
    @classmethod
    def _check_additions(cls, hosts: tuple[str, ...]) -> tuple[str, ...]:
        cleaned: list[str] = []
        for raw in hosts:
            host = normalise_host(raw)
            if is_hard_blocked(host):
                raise ValueError(f"{raw!r} is hard-blocked and cannot be allowlisted (FR-1)")
            if not is_valid_hostname(host):
                raise ValueError(f"{raw!r} is not a bare hostname")
            cleaned.append(host)
        return tuple(dict.fromkeys(cleaned))

    @field_validator("adapters")
    @classmethod
    def _fill_adapters(cls, value: dict[str, AdapterSettings]) -> dict[str, AdapterSettings]:
        return {**_default_adapters(), **value}

    @property
    def allowlist(self) -> tuple[str, ...]:
        """The effective allowlist: the hard-coded floor plus validated additions."""
        return tuple(dict.fromkeys((*FLOOR_HOSTS, *self.allowlist_additions)))


def load_apply_settings(path: Path = CONFIG_FILE) -> ApplySettings:
    """Read the `[apply]` table of the config file; a missing file means defaults.

    There is intentionally no override parameter and no environment lookup (FR-8).
    """
    if not path.is_file():
        return ApplySettings()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return ApplySettings.model_validate(data.get("apply", {}))
