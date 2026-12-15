"""Which sources a `sources check` (or a board verification) may sample, and how many postings.

Lives outside the CLI package so agents can reuse it without importing the CLI layer (FR-45).
"""

from typing import Final

from odyssean.connectors.registry import SourceRegistry, SourceState
from odyssean.domain.errors import PolicyViolation

CHECK_SAMPLE_POSTINGS: Final = 5  # `sources check` fetches at most this many postings


def checkable_sources(registry: SourceRegistry, source_id: str | None) -> list[str]:
    """Sources to sample: the enabled ones, or the one asked for (which must be able to run)."""
    if source_id is None:
        return registry.enabled_ids()
    state = registry.state(source_id)
    if state is not SourceState.ENABLED:
        detail = state.value
        if state is SourceState.NEEDS_CREDENTIALS:
            detail += f": {', '.join(registry.missing_credentials(source_id))}"
        raise PolicyViolation(f"{source_id} is {detail} and cannot be checked", source=source_id)
    return [source_id]
