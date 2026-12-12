"""FR-4, FR-5 (AC-4, AC-5): connector registry, tiers and the policy catalogue."""

from collections.abc import AsyncIterator
from datetime import date, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from atalanta.connectors.base import FetchContext
from atalanta.connectors.catalogue import AVOID_SOURCES, default_registry
from atalanta.connectors.registry import SourceRegistry, SourceState
from atalanta.domain.errors import PolicyViolation, RegistrationError, UnknownSource
from atalanta.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from atalanta.domain.raw import RawPosting

REVIEWED = date(2026, 12, 1)


def _policy(source_id: str = "fake", tier: SourceTier = SourceTier.DEFAULT_ON, **extra: Any) -> Any:
    fields: dict[str, Any] = {
        "source_id": source_id,
        "display_name": source_id.title(),
        "tier": tier,
        "tos_url": "https://example.com/terms",
        "tos_reviewed_on": REVIEWED,
        "rate_limit": RateLimit(requests_per_minute=30),
        "publication": Publication.AGGREGATE_OK,
        "attribution": "Data from the fake source",
        "checks_robots_txt": False,
        **extra,
    }
    return SourcePolicy(**fields)


class _Connector:
    def __init__(self, policy: Any) -> None:
        self.policy = policy

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        for _ in ():
            yield _  # pragma: no cover


def test_avoid_tier_cannot_be_enabled() -> None:
    """AC-5: `enable linkedin` is refused with the stated reason; the entry shows as blocked."""
    registry = default_registry()
    with pytest.raises(PolicyViolation, match="avoid"):
        registry.enable("linkedin")
    assert registry.state("linkedin") is SourceState.BLOCKED
    assert "linkedin" not in registry.enabled_ids()


def test_avoid_tier_connector_cannot_be_registered() -> None:
    """FR-5: the registry refuses to register a connector whose tier is avoid."""
    registry = SourceRegistry()
    with pytest.raises(RegistrationError, match="avoid"):
        registry.register(_Connector(_policy("bad", SourceTier.AVOID, notes="no")))
    assert registry.source_ids() == []


def test_catalogue_lists_the_four_avoid_sources_with_reasons() -> None:
    """AC-5: policy-only avoid entries exist for LinkedIn, Indeed, Jooble and Careerjet."""
    registry = default_registry()
    assert {p.source_id for p in AVOID_SOURCES} == {"linkedin", "indeed", "jooble", "careerjet"}
    for policy in AVOID_SOURCES:
        assert policy.tier is SourceTier.AVOID
        assert policy.publication is Publication.NEVER
        assert policy.notes.strip()
        assert registry.get_connector(policy.source_id) is None
        assert registry.reason(policy.source_id) == policy.notes


def test_tiers_on_a_clean_install() -> None:
    """AC-5: default_on enabled, opt_in disabled, avoid blocked."""
    registry = default_registry()
    registry.register(_Connector(_policy("ats")))
    registry.register(_Connector(_policy("adzuna", SourceTier.OPT_IN)))
    assert registry.state("ats") is SourceState.ENABLED
    assert registry.state("adzuna") is SourceState.DISABLED
    assert registry.state("jooble") is SourceState.BLOCKED


def test_default_on_can_be_disabled_and_reenabled() -> None:
    registry = SourceRegistry()
    registry.register(_Connector(_policy("ats")))
    registry.disable("ats")
    assert registry.state("ats") is SourceState.DISABLED
    registry.enable("ats")
    assert registry.state("ats") is SourceState.ENABLED


def test_opt_in_needs_enable_and_credentials() -> None:
    """FR-5: opt_in runs only when enabled and its credentials are present."""
    policy = _policy("adzuna", SourceTier.OPT_IN, requires_credentials=["ADZUNA_KEY"])
    registry = SourceRegistry(environ={})
    registry.register(_Connector(policy))
    assert registry.state("adzuna") is SourceState.DISABLED
    registry.enable("adzuna")
    assert registry.state("adzuna") is SourceState.NEEDS_CREDENTIALS
    assert "adzuna" not in registry.enabled_ids()
    with_key = SourceRegistry(environ={"ADZUNA_KEY": "k"}, enabled=["adzuna"])
    with_key.register(_Connector(policy))
    assert with_key.state("adzuna") is SourceState.ENABLED
    assert with_key.enabled_ids() == ["adzuna"]


def test_blank_credential_value_counts_as_missing() -> None:
    policy = _policy("adzuna", SourceTier.OPT_IN, requires_credentials=["ADZUNA_KEY"])
    registry = SourceRegistry(environ={"ADZUNA_KEY": "  "}, enabled=["adzuna"])
    registry.register(_Connector(policy))
    assert registry.state("adzuna") is SourceState.NEEDS_CREDENTIALS


def test_registration_fails_naming_the_invalid_field() -> None:
    """AC-4: a connector with no or an invalid policy fails registration naming the field."""
    future = date.today() + timedelta(days=30)
    broken = _policy("x").model_copy(update={"tos_reviewed_on": future})  # skips validation
    with pytest.raises(RegistrationError, match="tos_reviewed_on"):
        SourceRegistry().register(_Connector(broken))
    with pytest.raises(RegistrationError, match="policy"):
        SourceRegistry().register(_Connector(None))


def test_policy_that_fails_validation_is_a_validation_error_before_registry() -> None:
    with pytest.raises(ValidationError, match="tos_url"):
        SourcePolicy.model_validate({**_policy("x").model_dump(), "tos_url": "nope"})


def test_duplicate_and_unknown_ids() -> None:
    registry = SourceRegistry()
    registry.register(_Connector(_policy("ats")))
    with pytest.raises(RegistrationError, match="already registered"):
        registry.register(_Connector(_policy("ats")))
    with pytest.raises(UnknownSource, match="nope"):
        registry.enable("nope")
    with pytest.raises(UnknownSource, match="nope"):
        registry.state("nope")


def test_policy_only_entries_must_be_avoid_with_a_reason() -> None:
    registry = SourceRegistry()
    with pytest.raises(RegistrationError, match="avoid"):
        registry.register_policy_only(_policy("ok"))
    with pytest.raises(RegistrationError, match="reason"):
        registry.register_policy_only(_policy("bad", SourceTier.AVOID, notes=" "))


def test_enabled_ids_are_sorted_and_exclude_blocked() -> None:
    registry = default_registry()
    for name in ("zeta", "alpha"):
        registry.register(_Connector(_policy(name)))
    assert registry.enabled_ids() == ["alpha", "zeta"]
    assert registry.get_connector("alpha") is not None


def test_snapshot_exposes_policy_and_state_for_listing() -> None:
    registry = default_registry()
    rows = {row.policy.source_id: row for row in registry.entries()}
    assert rows["linkedin"].state is SourceState.BLOCKED
    assert rows["linkedin"].connector is None
