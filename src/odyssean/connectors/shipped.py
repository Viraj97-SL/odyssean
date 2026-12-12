"""The registry of every shipped connector (FR-4, FR-5, FR-13).

`build_registry` is the one place that lists what ships: the default-on ATS, HN, sponsor-register
and ONS connectors, the opt-in keyed and scraped ones, and the policy-only `avoid` catalogue.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from odyssean.config.settings import Settings
from odyssean.connectors.ats.ashby import AshbyConnector
from odyssean.connectors.ats.greenhouse import GreenhouseConnector
from odyssean.connectors.ats.lever import LeverConnector
from odyssean.connectors.ats.personio import PersonioConnector
from odyssean.connectors.ats.smartrecruiters import SmartRecruitersConnector
from odyssean.connectors.ats.workable import WorkableConnector
from odyssean.connectors.catalogue import default_registry
from odyssean.connectors.dwp import DwpConnector
from odyssean.connectors.hn import HnConnector
from odyssean.connectors.opt_in import register_opt_in_connectors
from odyssean.connectors.registry import SourceRegistry
from odyssean.connectors.sponsor_register import SponsorRegisterConnector
from odyssean.reference.ons import OnsVacanciesConnector


def build_registry(
    settings: Settings,
    *,
    environ: Mapping[str, str] | None = None,
    enabled: Iterable[str] = (),
    disabled: Iterable[str] = (),
) -> SourceRegistry:
    """Every shipped connector plus the policy catalogue, with the given enabled state."""
    registry = default_registry(environ=environ, enabled=enabled, disabled=disabled)
    for connector in (
        GreenhouseConnector(),
        LeverConnector(),
        AshbyConnector(),
        SmartRecruitersConnector(),
        WorkableConnector(),
        PersonioConnector(),
        SponsorRegisterConnector(),
        OnsVacanciesConnector(),
        HnConnector(),
        DwpConnector(),
    ):
        registry.register(connector)
    register_opt_in_connectors(registry, settings)
    return registry
