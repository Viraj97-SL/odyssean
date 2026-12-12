"""The adapter contract of assisted apply (SPEC-003 section 8.4, A33).

An adapter is data and small pure functions, never a free-form browser agent: it declares the
hosts it owns, the labels of its submit buttons (fed to `ActionGuard`), CAPTCHA indicators,
extra field rules on top of the shared library (A31), a confirmation detector, and the name of its
fixture pack. Adding an adapter requires saved local fixtures and mapping tests (NFR-8):
`check_adapter_contract` is what CI uses to enforce that.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Final, Protocol, runtime_checkable

from odyssean.apply.hosts import FLOOR_HOSTS, normalise_host
from odyssean.apply.mapping.rules import Rule
from odyssean.apply.models import AtsName


class AdapterError(ValueError):
    """An adapter or registry is misconfigured."""


@runtime_checkable
class AtsAdapter(Protocol):
    """What the plan builder and fill layer may rely on."""

    @property
    def name(self) -> AtsName: ...

    @property
    def hosts(self) -> tuple[str, ...]: ...

    @property
    def submit_labels(self) -> tuple[str, ...]: ...

    @property
    def captcha_indicators(self) -> tuple[str, ...]: ...

    @property
    def fixture_pack(self) -> str: ...

    @property
    def api_schema_supported(self) -> bool: ...

    def field_rules(self) -> tuple[Rule, ...]: ...

    def detect_confirmation(self, url: str, page_text: str) -> str | None: ...


class BaseAdapter:
    """Inert defaults; a concrete adapter overrides only what its ATS needs."""

    name: ClassVar[AtsName]
    hosts: ClassVar[tuple[str, ...]] = ()
    submit_labels: ClassVar[tuple[str, ...]] = ()
    captcha_indicators: ClassVar[tuple[str, ...]] = ()
    fixture_pack: ClassVar[str] = ""
    api_schema_supported: ClassVar[bool] = False  # True for Greenhouse (`questions=true`)

    def field_rules(self) -> tuple[Rule, ...]:
        """Extra rules for this ATS, added to the shared library (A31)."""
        return ()

    def detect_confirmation(self, url: str, page_text: str) -> str | None:
        """The rule id of a confirmation signal, or None. A37 implements it per ATS."""
        return None


MIN_FIXTURES: Final = 1


def _pack_problems(adapter: AtsAdapter, fixtures_root: Path) -> list[str]:
    pack = fixtures_root / adapter.fixture_pack
    if not adapter.fixture_pack or not pack.is_dir():
        return [f"{adapter.name}: fixture pack {adapter.fixture_pack!r} not found"]
    forms = sorted(pack.glob("*.html"))
    if len(forms) < MIN_FIXTURES:
        return [f"{adapter.name}: fixture pack has no forms"]
    missing = [f.name for f in forms if not f.with_suffix(".truth.json").exists()]
    return [f"{adapter.name}: fixture pack form without truth file: {m}" for m in missing]


def check_adapter_contract(adapter: AtsAdapter, fixtures_root: Path) -> list[str]:
    """Human-readable contract violations of one adapter (empty when it is complete)."""
    problems = _pack_problems(adapter, fixtures_root)
    if not adapter.submit_labels or not all(label.strip() for label in adapter.submit_labels):
        problems.append(f"{adapter.name}: needs non-empty submit labels")
    if not adapter.hosts:
        problems.append(f"{adapter.name}: needs at least one host")
    outside = [h for h in adapter.hosts if normalise_host(h) not in FLOOR_HOSTS]
    problems += [f"{adapter.name}: host {h} is not in the allowlist floor" for h in outside]
    return problems
