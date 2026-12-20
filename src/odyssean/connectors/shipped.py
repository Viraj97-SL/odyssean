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
from odyssean.connectors.queries import dwp_queries
from odyssean.connectors.registry import SourceRegistry
from odyssean.connectors.sponsor_register import SponsorRegisterConnector
from odyssean.reference.ons import OnsVacanciesConnector

BYTES_PER_MIB = 1024 * 1024


def build_registry(
    settings: Settings,
    *,
    environ: Mapping[str, str] | None = None,
    enabled: Iterable[str] = (),
    disabled: Iterable[str] = (),
) -> SourceRegistry:
    """Every shipped connector plus the policy catalogue, with the given enabled state."""
    registry = default_registry(environ=environ, enabled=enabled, disabled=disabled)
    ats_cap = settings.ats_max_response_mb * BYTES_PER_MIB
    for connector in (
        GreenhouseConnector(max_response_bytes=ats_cap),
        LeverConnector(max_response_bytes=ats_cap),
        AshbyConnector(max_response_bytes=ats_cap),
        SmartRecruitersConnector(),
        WorkableConnector(max_response_bytes=ats_cap),
        PersonioConnector(),
        SponsorRegisterConnector(),
        OnsVacanciesConnector(),
        HnConnector(),
        DwpConnector(queries=dwp_queries(settings.role_scope)),
    ):
        registry.register(connector)
    register_opt_in_connectors(registry, settings)
    return registry
