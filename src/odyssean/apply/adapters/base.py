"""The adapter contract of assisted apply (SPEC-003 section 8.4, A33).

An adapter is data and small pure functions, never a free-form browser agent: it declares the
hosts it owns, the labels of its submit buttons (fed to `ActionGuard`), CAPTCHA indicators,
extra field rules on top of the shared library (A31), a confirmation detector, and the name of its
fixture pack. Adding an adapter requires saved local fixtures and mapping tests (NFR-8):
`check_adapter_contract` is what CI uses to enforce that.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import ClassVar, Final, Protocol, runtime_checkable
from urllib.parse import urlsplit

from odyssean.apply.adapters.confirmation import ConfirmationRule, match_rule
from odyssean.apply.allowlist import parse_url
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

    @property
    def confirmation_rules(self) -> tuple[ConfirmationRule, ...]: ...


# Bot-wall indicators shared by all adapters (FR-6): CSS selectors, evaluated by the fill layer.
COMMON_CAPTCHA_INDICATORS: Final[tuple[str, ...]] = (
    "iframe[src*='recaptcha']",
    "iframe[src*='hcaptcha']",
    "iframe[src*='turnstile']",
    ".g-recaptcha",
    ".h-captcha",
    ".cf-turnstile",
    "[data-widget='turnstile-standin']",
)


class BaseAdapter:
    """Inert defaults; a concrete adapter overrides only what its ATS needs."""

    name: ClassVar[AtsName]
    hosts: ClassVar[tuple[str, ...]] = ()
    submit_labels: ClassVar[tuple[str, ...]] = ()
    captcha_indicators: ClassVar[tuple[str, ...]] = ()
    fixture_pack: ClassVar[str] = ""
    api_schema_supported: ClassVar[bool] = False  # True for Greenhouse (`questions=true`)
    # Path shape of a hosted application page (assumption A2); groups are the ids it carries.
    url_path: ClassVar[re.Pattern[str] | None] = None
    # Confirmation-page signals (A37): URL path shape plus text marker, per ATS.
    confirmation_rules: ClassVar[tuple[ConfirmationRule, ...]] = ()

    def parse_application_url(self, url: str) -> tuple[str, ...] | None:
        """The ids in an application URL (e.g. board and job id), or None if it is not one.

        Strict: https on 443, an exact adapter host, no userinfo, a path that matches in full.
        Query and fragment are ignored.
        """
        parsed = parse_url(url)
        if parsed is None or self.url_path is None:
            return None
        if parsed.scheme != "https" or parsed.port not in {None, 443}:
            return None
        if parsed.host not in {normalise_host(h) for h in self.hosts}:
            return None
        match = self.url_path.fullmatch(urlsplit(url).path)
        return match.groups() if match else None

    def field_rules(self) -> tuple[Rule, ...]:
        """Extra rules for this ATS, added to the shared library (A31)."""
        return ()

    def detect_confirmation(self, url: str, page_text: str) -> str | None:
        """The rule id of a confirmation signal (path shape and text marker), or None."""
        return match_rule(self.confirmation_rules, url, page_text)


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
