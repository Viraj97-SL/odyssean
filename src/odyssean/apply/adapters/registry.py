"""Adapter registry: lookup by exact host, per-adapter enable switch (A33, FR-1)."""

from __future__ import annotations

from collections.abc import Iterable

from odyssean.apply.adapters.ashby import AshbyAdapter
from odyssean.apply.adapters.base import AdapterError, AtsAdapter
from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.adapters.lever import LeverAdapter
from odyssean.apply.allowlist import host_of
from odyssean.apply.hosts import normalise_host
from odyssean.apply.settings import ATS_NAMES, ApplySettings


class AdapterRegistry:
    """One adapter per supported ATS. Unknown or disabled adapters mean "apply manually"."""

    def __init__(self, adapters: Iterable[AtsAdapter] = ()) -> None:
        self._by_name: dict[str, AtsAdapter] = {}
        for adapter in adapters:
            if adapter.name not in ATS_NAMES:
                raise AdapterError(f"unsupported ATS {adapter.name!r}")
            if adapter.name in self._by_name:
                raise AdapterError(f"duplicate adapter for {adapter.name!r}")
            self._by_name[adapter.name] = adapter

    def all(self) -> list[AtsAdapter]:
        return list(self._by_name.values())

    def get(self, name: str) -> AtsAdapter | None:
        return self._by_name.get(name)

    def enabled(self, settings: ApplySettings) -> list[AtsAdapter]:
        """Adapters not switched off by `apply.adapters.<ats>.enabled = false`."""
        return [a for a in self._by_name.values() if _is_enabled(settings, a.name)]

    def for_url(self, url: str, settings: ApplySettings | None = None) -> AtsAdapter | None:
        """The enabled adapter that owns the URL's exact host, or None."""
        host = host_of(url)
        if host is None:
            return None
        candidates = self.all() if settings is None else self.enabled(settings)
        return next(
            (a for a in candidates if host in {normalise_host(h) for h in a.hosts}),
            None,
        )


def _is_enabled(settings: ApplySettings, name: str) -> bool:
    adapter_settings = settings.adapters.get(name)
    return adapter_settings.enabled if adapter_settings is not None else True


def default_registry() -> AdapterRegistry:
    """The shipped adapters: Greenhouse (A34), Lever (A35), Ashby (A36)."""
    return AdapterRegistry([GreenhouseAdapter(), LeverAdapter(), AshbyAdapter()])
