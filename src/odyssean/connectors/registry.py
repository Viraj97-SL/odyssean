"""Connector registry: tiers, enabled state and policy validation (FR-4, FR-5).

Registration re-validates the declared `SourcePolicy`, so a connector with a missing or invalid
policy never enters the registry, and refuses the `avoid` tier outright. `avoid` sources exist
only as policy entries (`register_policy_only`) so that `sources list` can show them as blocked
with the reason. Enabled state is held in memory; the CLI (T57) persists it and passes it in.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from pydantic import ValidationError

from odyssean.connectors.base import Connector
from odyssean.domain.errors import PolicyViolation, RegistrationError, UnknownSource
from odyssean.domain.policy import SourcePolicy, SourceTier


class SourceState(StrEnum):
    ENABLED = "enabled"
    DISABLED = "disabled"
    NEEDS_CREDENTIALS = "needs_credentials"  # opt_in, enabled, but a credential is missing
    BLOCKED = "blocked"  # avoid tier: cannot be enabled


@dataclass(frozen=True)
class RegistryEntry:
    """One row for `sources list`."""

    policy: SourcePolicy
    connector: Connector | None
    state: SourceState


def _validated(connector: Connector) -> SourcePolicy:
    policy = getattr(connector, "policy", None)
    if not isinstance(policy, SourcePolicy):
        raise RegistrationError("connector declares no valid `policy` (a SourcePolicy)")
    try:
        return SourcePolicy.model_validate(policy.model_dump())
    except ValidationError as exc:
        fields = ", ".join(sorted({".".join(map(str, e["loc"])) for e in exc.errors()}))
        raise RegistrationError(f"invalid source policy: {fields}") from exc


class SourceRegistry:
    """Holds connectors and policy-only entries, keyed by `source_id`."""

    def __init__(
        self,
        *,
        environ: Mapping[str, str] | None = None,
        enabled: Iterable[str] = (),
        disabled: Iterable[str] = (),
    ) -> None:
        self._environ = os.environ if environ is None else environ
        self._enabled = set(enabled)
        self._disabled = set(disabled)
        self._policies: dict[str, SourcePolicy] = {}
        self._connectors: dict[str, Connector] = {}

    def register(self, connector: Connector) -> None:
        """Add a connector after validating its policy; refuses the `avoid` tier."""
        policy = _validated(connector)
        if policy.tier is SourceTier.AVOID:
            raise RegistrationError(
                f"{policy.source_id}: tier avoid has no shipped connector and cannot be registered"
            )
        self._add_policy(policy)
        self._connectors[policy.source_id] = connector

    def register_policy_only(self, policy: SourcePolicy) -> None:
        """Add a catalogue entry with no connector; only `avoid` sources, each with a reason."""
        if policy.tier is not SourceTier.AVOID:
            raise RegistrationError(f"{policy.source_id}: policy-only entries must be tier avoid")
        if not policy.notes.strip():
            raise RegistrationError(f"{policy.source_id}: an avoid entry needs a reason in notes")
        self._add_policy(policy)

    def _add_policy(self, policy: SourcePolicy) -> None:
        if policy.source_id in self._policies:
            raise RegistrationError(f"{policy.source_id}: already registered")
        self._policies[policy.source_id] = policy

    def source_ids(self) -> list[str]:
        return sorted(self._policies)

    def policy(self, source_id: str) -> SourcePolicy:
        try:
            return self._policies[source_id]
        except KeyError:
            raise UnknownSource(f"unknown source: {source_id}") from None

    def get_connector(self, source_id: str) -> Connector | None:
        self.policy(source_id)
        return self._connectors.get(source_id)

    def reason(self, source_id: str) -> str:
        """Why a source is avoided (its policy notes)."""
        return self.policy(source_id).notes

    def enable(self, source_id: str) -> None:
        """Mark a source as wanted. Refuses `avoid`; credentials are checked by `state`."""
        policy = self.policy(source_id)
        if policy.tier is SourceTier.AVOID:
            raise PolicyViolation(
                f"{source_id} is tier avoid and cannot be enabled: {policy.notes}", source=source_id
            )
        self._disabled.discard(source_id)
        self._enabled.add(source_id)

    def disable(self, source_id: str) -> None:
        self.policy(source_id)
        self._enabled.discard(source_id)
        self._disabled.add(source_id)

    def state(self, source_id: str) -> SourceState:
        policy = self.policy(source_id)
        if policy.tier is SourceTier.AVOID:
            return SourceState.BLOCKED
        wanted = source_id in self._enabled or (
            policy.tier is SourceTier.DEFAULT_ON and source_id not in self._disabled
        )
        if not wanted:
            return SourceState.DISABLED
        if any(not self._environ.get(name, "").strip() for name in policy.requires_credentials):
            return SourceState.NEEDS_CREDENTIALS
        return SourceState.ENABLED

    def enabled_ids(self) -> list[str]:
        """Sources that may run now."""
        return [sid for sid in self.source_ids() if self.state(sid) is SourceState.ENABLED]

    def entries(self) -> list[RegistryEntry]:
        return [
            RegistryEntry(self._policies[sid], self._connectors.get(sid), self.state(sid))
            for sid in self.source_ids()
        ]

    def missing_credentials(self, source_id: str) -> list[str]:
        """Names of required environment variables that are unset or blank for this source."""
        policy = self.policy(source_id)
        return [n for n in policy.requires_credentials if not self._environ.get(n, "").strip()]

    def uk_focused_ids(self) -> frozenset[str]:
        """Sources whose policy says their postings are UK roles (read by salary enrichment)."""
        return frozenset(sid for sid, policy in self._policies.items() if policy.uk_focused)
