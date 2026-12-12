"""Policy catalogue: policy-only entries for sources we deliberately do not connect to (FR-5).

Terms were read for R-03 on 2026-12-12. The Jooble and Careerjet terms were not obtainable (R-03
section 8), so their entries record the design reason (publisher-oriented partner APIs) and that
gap, not a quoted clause. Shipped connectors declare their own policy next to their code.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Final

from pydantic import HttpUrl

from odyssean.connectors.registry import SourceRegistry
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier

_REVIEWED: Final = date(2026, 12, 12)
_NEVER_CALLED: Final = RateLimit(requests_per_minute=1)  # required by the model; never used


def _avoid(source_id: str, name: str, tos_url: str, reason: str) -> SourcePolicy:
    return SourcePolicy(
        source_id=source_id,
        display_name=name,
        tier=SourceTier.AVOID,
        tos_url=HttpUrl(tos_url),
        tos_reviewed_on=_REVIEWED,
        rate_limit=_NEVER_CALLED,
        publication=Publication.NEVER,
        attribution="",
        checks_robots_txt=False,
        notes=reason,
    )


AVOID_SOURCES: Final[tuple[SourcePolicy, ...]] = (
    _avoid(
        "linkedin",
        "LinkedIn",
        "https://www.linkedin.com/legal/user-agreement",
        "User Agreement section 8.2 bans crawlers, plugins and bots; active litigation against "
        "scrapers. Never fetched or automated directly.",
    ),
    _avoid(
        "indeed",
        "Indeed",
        "https://uk.indeed.com/legal",
        "Terms prohibit automating Indeed Apply and the public search API is retired; the general "
        "scraping clause was not fully read. Never fetched or automated directly.",
    ),
    _avoid(
        "jooble",
        "Jooble",
        "https://jooble.org/api/about",
        "Partner API is for webmasters displaying results on their own site; site terms were not "
        "obtained. Avoided until written terms allow batch, non-display use.",
    ),
    _avoid(
        "careerjet",
        "Careerjet",
        "https://www.careerjet.com/partners/api",
        "Partner API requires the end user's IP and user agent on every call, so it fits live "
        "display, not batch collection; terms were not obtained. Avoided.",
    ),
)


def default_registry(
    *,
    environ: Mapping[str, str] | None = None,
    enabled: Iterable[str] = (),
    disabled: Iterable[str] = (),
) -> SourceRegistry:
    """A registry holding the policy-only catalogue; shipped connectors register on top."""
    registry = SourceRegistry(environ=environ, enabled=enabled, disabled=disabled)
    for policy in AVOID_SOURCES:
        registry.register_policy_only(policy)
    return registry
