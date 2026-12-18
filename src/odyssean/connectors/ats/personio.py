"""Personio connector (FR-7, AC-7): first-party parser for the public XML feed.

`ats-scrapers` reads Personio's JSON search endpoints and fills descriptions by scraping HTML
pages, which is not the documented feed, so this connector reads the documented one:
`GET https://{slug}.jobs.personio.de/xml?language=en` (R-03 S18). Personio answers in German
unless a language is requested, and the feed does not say which language it served, so the
language we asked for is recorded in `payload["language_requested"]`; the enrichment stage's
language detection decides what the text actually is (SPEC-001 section 10). Without the language
parameter this feed can come back with empty descriptions, so English is always requested.

Each tenant has its own host, so the client's declared hosts come from the employer list
(`build_client(shared, employers)`); a client built without employers refuses every host. The XML
is untrusted: DOCTYPE and entity declarations are refused before parsing (T-07), the body is
already size-capped by the shared client, and any failure is a typed `ParseError`.

Board check: this connector is not an `AtsConnector`, so discovery does not verify Personio
boards. The feed has no company-name element (`subcompany` names a legal entity or sub-unit and
may differ per position), so no vendor-stated name would be reported for it anyway.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET  # DOCTYPE and ENTITY are refused before parsing
from collections.abc import AsyncIterator, Iterable
from datetime import date
from typing import Any, ClassVar, Final

from odyssean.connectors.base import FetchContext
from odyssean.connectors.http.client import HttpClient, SourceClient
from odyssean.domain.employer import Employer
from odyssean.domain.errors import ParseError, SourceUnavailable
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

_HOST_SUFFIX: Final = ".jobs.personio.de"
_HOST_LABEL: Final = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_HTTP_NOT_FOUND: Final = 404
_HTTP_OK: Final = 200
_FORBIDDEN_DECLARATIONS: Final = ("<!doctype", "<!entity")
_STRUCTURED_FIELDS: Final = (
    ("subcompany", "subcompany"), ("department", "department"),
    ("seniority", "seniority"), ("occupation", "occupation"),
    ("occupationCategory", "occupation_category"), ("yearsOfExperience", "years_of_experience"),
    ("keywords", "keywords"), ("employmentType", "employment_type"), ("schedule", "schedule"),
)  # fmt: skip

_POLICY = SourcePolicy(
    source_id="personio",
    display_name="Personio job boards",
    tier=SourceTier.DEFAULT_ON,
    tos_url="https://www.personio.com/legal-notice/",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=30),
    publication=Publication.AGGREGATE_NONCOMMERCIAL,
    attribution="Postings from Personio public career pages",
    checks_robots_txt=False,
    notes=(
        "Public XML feed 'for the company career site', German by default (R-03 S18). Aggregate "
        "publication terms were not obtained, so only non-commercial snapshots use it."
    ),
)


def _text(element: ET.Element, tag: str) -> str | None:
    value = (element.findtext(tag) or "").strip()
    return value or None


def _offices(position: ET.Element) -> str | None:
    names = [_text(position, "office")]
    names += [(o.text or "").strip() for o in position.findall("additionalOffices/office")]
    return " | ".join(dict.fromkeys(n for n in names if n)) or None


def _description(position: ET.Element) -> str | None:
    combined = _text(position, "jobDescriptionCombined")
    if combined:
        return combined
    parts = []
    for section in position.findall("jobDescriptions/jobDescription"):
        name, value = _text(section, "name"), _text(section, "value")
        if value:
            parts.append(f"<h2>{name}</h2>{value}" if name else value)
    return "".join(parts) or None


def parse_feed(content: bytes, *, source: str) -> list[ET.Element]:
    """The `<position>` elements of a feed, refusing anything but a plain UTF-8 document."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError("feed is not valid UTF-8", source=source) from exc
    lowered = text.lower()
    if any(marker in lowered for marker in _FORBIDDEN_DECLARATIONS):
        raise ParseError("feed contains a DOCTYPE or ENTITY declaration", source=source)
    try:
        root = ET.fromstring(text)  # noqa: S314  # declarations refused above
    except ET.ParseError as exc:
        raise ParseError("feed is not well-formed XML", source=source) from exc
    if root.tag != "workzag-jobs":
        raise ParseError(f"unexpected feed root <{root.tag[:40]}>", source=source)
    return root.findall("position")


class PersonioConnector:
    """Fetches the XML feed of each active Personio employer."""

    vendor: ClassVar[str] = "personio"
    language: ClassVar[str] = "en"
    policy: SourcePolicy = _POLICY

    @staticmethod
    def host_for(slug: str) -> str | None:
        """The tenant host for a slug, or None when the slug is not a plain host label."""
        label = slug.lower()
        return f"{label}{_HOST_SUFFIX}" if _HOST_LABEL.fullmatch(label) else None

    def _boards(self, employers: Iterable[Employer]) -> list[Employer]:
        return [
            e
            for e in employers
            if e.active and e.ats_vendor == self.vendor and e.board_slug is not None
        ]

    def hosts_for(self, employers: Iterable[Employer]) -> frozenset[str]:
        """Tenant hosts of the active Personio employers (the runner reads this, T-25)."""
        hosts = {self.host_for(str(e.board_slug)) for e in self._boards(employers)}
        return frozenset(h for h in hosts if h)

    def build_client(self, shared: HttpClient, employers: Iterable[Employer] = ()) -> SourceClient:
        """The per-source client; hosts come from the employers, none given means none allowed."""
        return shared.for_source(
            self.policy.source_id,
            self.policy.rate_limit,
            allowed_hosts=self.hosts_for(employers),
            checks_robots_txt=self.policy.checks_robots_txt,
        )

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        for employer in self._boards(ctx.employers):
            if ctx.cap_reached():
                ctx.stats.mark_incomplete(f"cap of {ctx.max_postings} postings reached")
                return
            for position in await self._positions(ctx, employer):
                if ctx.cap_reached():
                    ctx.stats.mark_incomplete(f"cap of {ctx.max_postings} postings reached")
                    return
                yield self._to_posting(ctx, employer, position)

    async def _positions(self, ctx: FetchContext, employer: Employer) -> list[ET.Element]:
        slug = str(employer.board_slug)
        host = self.host_for(slug)
        if host is None:
            ctx.stats.mark_incomplete(f"invalid board slug: personio/{slug[:40]}")
            return []
        source = self.policy.source_id
        response = await ctx.http.get(f"https://{host}/xml", params={"language": self.language})
        if response.status_code == _HTTP_NOT_FOUND:
            ctx.stats.mark_incomplete(f"board not found: personio/{slug}")
            return []
        if response.status_code != _HTTP_OK:
            raise SourceUnavailable(
                f"feed answered {response.status_code}",
                source=source,
                status_code=response.status_code,
            )
        ctx.stats.pages_fetched += 1
        positions = parse_feed(response.content, source=source)
        if not positions:
            ctx.stats.mark_incomplete(f"empty board: personio/{slug}")
        return positions

    def _to_posting(
        self, ctx: FetchContext, employer: Employer, position: ET.Element
    ) -> RawPosting:
        job_id, title = _text(position, "id"), _text(position, "name")
        if job_id is None or title is None:
            raise ParseError("position without an id or a name", source=self.policy.source_id)
        url = _text(position, "applyUrl")
        host = self.host_for(str(employer.board_slug))
        if url is None or not url.startswith("https://"):
            url = f"https://{host}/job/{job_id}"
        payload: dict[str, Any] = {
            name: value for tag, name in _STRUCTURED_FIELDS if (value := _text(position, tag))
        }
        payload["language_requested"] = self.language
        payload["employer_slug"] = employer.board_slug
        return ctx.posting(
            source_job_id=job_id,
            source_url=url,
            apply_url=url,
            title=title,
            company_name=employer.name,
            location_raw=_offices(position),
            description=_description(position),
            posted_at_raw=_text(position, "createdAt"),
            employment_type_raw=_text(position, "schedule") or _text(position, "employmentType"),
            payload=payload,
        )
