"""Registration of the opt-in keyed connectors (FR-13).

They are registered with their policies so `sources list` shows them, but a source only runs once
it is enabled and its credentials are set (registry state `needs_credentials` otherwise).
"""

from __future__ import annotations

from atalanta.config.settings import Settings
from atalanta.connectors.adzuna import AdzunaConnector
from atalanta.connectors.reed import ReedConnector
from atalanta.connectors.registry import SourceRegistry


def register_opt_in_connectors(registry: SourceRegistry, settings: Settings) -> None:
    """Add the Adzuna and Reed connectors, built from the user's own keys."""
    registry.register(AdzunaConnector.from_settings(settings))
    registry.register(ReedConnector.from_settings(settings))
