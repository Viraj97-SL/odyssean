"""Builds the collaborators the pipeline commands share (T57).

`make_http_client` is the seam tests replace to serve recorded fixtures; everything else is
pure assembly from `Settings`.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from pydantic import SecretStr

from odyssean.cli.source_state import load_choices
from odyssean.config.settings import ENV_PREFIX, Settings
from odyssean.connectors.http.cache import ResponseCache
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry
from odyssean.connectors.shipped import build_registry
from odyssean.observability.observer import Observability
from odyssean.pipeline.runner import RunConfig

if TYPE_CHECKING:
    from odyssean.llm.accounting import UsageReport

REFERENCE_DIRNAME: Final = "reference"
HTTP_CACHE_DIRNAME: Final = "http_cache"
SOURCES_PREFIX: Final = f"{ENV_PREFIX}SOURCES_"


def credential_environ(settings: Settings) -> dict[str, str]:
    """The process environment plus the source keys read from `.env` (settings read both)."""
    merged = dict(os.environ)
    for name, value in settings.sources.model_dump().items():
        if isinstance(value, SecretStr) and value.get_secret_value().strip():
            merged[f"{SOURCES_PREFIX}{name}".upper()] = value.get_secret_value()
    return merged


def load_registry(settings: Settings, environ: Mapping[str, str] | None = None) -> SourceRegistry:
    """Every shipped connector with the user's saved enable/disable choices applied."""
    choices = load_choices(settings.data_dir)
    return build_registry(
        settings,
        environ=credential_environ(settings) if environ is None else environ,
        enabled=choices.enabled,
        disabled=choices.disabled,
    )


def make_http_client(settings: Settings) -> HttpClient:
    """The shared HTTP client; responses are cached on disk under the data directory."""
    return HttpClient(cache=ResponseCache(settings.data_dir / HTTP_CACHE_DIRNAME))


def run_config(settings: Settings) -> RunConfig:
    return RunConfig(
        description_max_chars=settings.description_max_chars,
        raw_retention_days=settings.raw_retention_days,
        source_deadline_seconds=settings.source_deadline_seconds or None,
        source_deadline_overrides=settings.source_deadline_overrides,
        fetch_batch_size=settings.fetch_batch_size,
        io_threads=settings.io_threads,
        lease=timedelta(minutes=settings.run_lease_minutes),
        reference_dir=reference_dir(settings.data_dir),
    )


def reference_dir(data_dir: Path) -> Path:
    return data_dir / REFERENCE_DIRNAME


def llm_usage(settings: Settings) -> Callable[[], UsageReport]:
    """Usage of the configured LLM client; the default no-op client reports zero calls."""
    from odyssean.llm.accounting import BudgetedLLM, LLMBudget
    from odyssean.llm.factory import build_llm_client

    budget = LLMBudget(settings.llm.max_calls_per_run, settings.llm.max_cost_usd_per_run)
    return BudgetedLLM(build_llm_client(settings.llm), budget).report


def make_observability(settings: Settings) -> Observability:
    """Tracer, healthcheck pinger and failure alerter, each only if configured (SPEC-004)."""
    return Observability.from_settings(settings, os.environ)


def new_run_id() -> str:
    return uuid.uuid4().hex


def today() -> date:
    """Today in UTC; a seam so tests can fix the date the publication gate judges against."""
    return datetime.now(UTC).date()
