"""FR-1, FR-10, FR-11, NFR-8 (A33): the adapter protocol, registry and per-adapter contract."""

from pathlib import Path
from typing import ClassVar

import pytest

from odyssean.apply.adapters.base import (
    AdapterError,
    BaseAdapter,
    check_adapter_contract,
)
from odyssean.apply.adapters.registry import AdapterRegistry, default_registry
from odyssean.apply.hosts import FLOOR_HOSTS
from odyssean.apply.mapping.rules import Rule
from odyssean.apply.models import AtsName
from odyssean.apply.settings import ApplySettings

FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "apply"


class _Good(BaseAdapter):
    name: ClassVar[AtsName] = "greenhouse"
    hosts: ClassVar[tuple[str, ...]] = ("job-boards.greenhouse.io", "boards.greenhouse.io")
    submit_labels: ClassVar[tuple[str, ...]] = ("Submit Application",)
    captcha_indicators: ClassVar[tuple[str, ...]] = (
        "iframe[src*='recaptcha']",
        "[data-widget='turnstile-standin']",
    )
    fixture_pack: ClassVar[str] = "greenhouse"


class _NoLabels(_Good):
    submit_labels = ()


class _BadHost(_Good):
    hosts = ("evil.example.com",)


class _NoPack(_Good):
    fixture_pack = "missing_pack"


def test_each_adapter_has_fixture_pack_and_submit_labels() -> None:
    """NFR-8: each registered adapter has a fixture pack, submit labels and an allowed host."""
    for adapter in default_registry().all():
        assert check_adapter_contract(adapter, FIXTURE_ROOT) == [], adapter.name


def test_contract_checker_accepts_a_complete_adapter() -> None:
    """NFR-8: a stub adapter over the real Greenhouse pack satisfies the contract."""
    assert check_adapter_contract(_Good(), FIXTURE_ROOT) == []


@pytest.mark.parametrize(
    ("adapter", "fragment"),
    [
        (_NoLabels(), "submit labels"),
        (_BadHost(), "allowlist"),
        (_NoPack(), "fixture pack"),
    ],
)
def test_contract_checker_names_what_is_missing(adapter: BaseAdapter, fragment: str) -> None:
    """NFR-8: each missing piece is reported, so adding an adapter without fixtures fails CI."""
    problems = check_adapter_contract(adapter, FIXTURE_ROOT)
    assert any(fragment in p for p in problems), problems


def test_registry_finds_adapter_by_exact_host_only() -> None:
    """FR-1: lookup by URL uses the parsed host; lookalike hosts and bad URLs match nothing."""
    registry = AdapterRegistry([_Good()])
    assert registry.for_url("https://job-boards.greenhouse.io/acme/jobs/1") is not None
    for url in (
        "https://job-boards.greenhouse.io.evil.example/acme/jobs/1",
        "https://evilgreenhouse.io/acme",
        "https://job-boards.greenhouse.io@evil.example/x",
        "not a url",
        "",
    ):
        assert registry.for_url(url) is None, url


def test_registry_rejects_duplicate_names_and_unknown_ats() -> None:
    """NFR-8: one adapter per ATS and only the supported names."""
    with pytest.raises(AdapterError, match="duplicate"):
        AdapterRegistry([_Good(), _Good()])

    class _Unknown(_Good):
        name = "workday"  # type: ignore[assignment]

    with pytest.raises(AdapterError, match="unsupported"):
        AdapterRegistry([_Unknown()])  # type: ignore[list-item]


def test_disabled_adapter_is_not_returned_and_url_falls_to_manual() -> None:
    """Rollback: `apply.adapters.<ats>.enabled = false` disables one adapter individually."""
    registry = AdapterRegistry([_Good()])
    settings = ApplySettings.model_validate({"adapters": {"greenhouse": {"enabled": False}}})
    url = "https://job-boards.greenhouse.io/acme/jobs/1"
    assert registry.for_url(url, settings) is None
    assert registry.enabled(settings) == []
    assert registry.for_url(url, ApplySettings()) is not None


def test_adapter_defaults_are_inert_and_extra_rules_come_from_the_adapter() -> None:
    """Contract: defaults add no rules, no API schema and detect no confirmation."""
    adapter = _Good()
    assert adapter.field_rules() == ()
    assert adapter.detect_confirmation("https://x/y", "Thanks") is None
    assert adapter.api_schema_supported is False

    class _WithRule(_Good):
        def field_rules(self) -> tuple[Rule, ...]:
            return (Rule("city", (r"town",)),)

    assert len(_WithRule().field_rules()) == 1


def test_registry_hosts_are_covered_by_the_floor_allowlist() -> None:
    """FR-1: adapters cannot widen the allowlist; every adapter host is a floor host."""
    for adapter in default_registry().all():
        assert set(adapter.hosts) <= set(FLOOR_HOSTS)
