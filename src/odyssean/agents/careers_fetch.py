"""Optional `fetch_careers_page` tool: a careful page reader, OFF by default (FR-38 MAY; T-62).

The rules, each enforced before any byte is read:
- HTTPS only; no credentials in the URL; no LinkedIn or Indeed host, ever (hard block, any country
  domain, checked before DNS).
- Every address the host resolves to must be public (`ipaddress.is_global`); a host with any
  private, loopback, link-local (cloud metadata), reserved or multicast address is refused. The
  request then goes to the checked address itself (Host header and SNI keep the name), so the
  name cannot resolve to something else between the check and the request.
- Redirects are followed by hand, at most three, each one checked again, and only within the
  registrable domain of the first URL (a small built-in list of UK and common two-part suffixes,
  not the full public-suffix list).
- robots.txt is read first and obeyed with our User-Agent; if it cannot be read (5xx, 401, 403,
  network error) the page is not fetched.
- Bodies are cut at a byte cap, only text content types are read, a host is hit at most once per
  interval and a run fetches a bounded number of pages.
- The extracted text is capped and returned only inside the untrusted fence.

The tool exists only when the caller builds it with `enabled=True` and puts its name in the
agent's allowlist; the default spec has neither.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Final
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import BaseModel, ConfigDict, Field

from odyssean.agents.tools import Tool, make_tool
from odyssean.agents.untrusted import wrap_untrusted
from odyssean.connectors.http.client import DEFAULT_USER_AGENT

Resolver = Callable[[str], Awaitable[list[str]]]
Clock = Callable[[], float]
TOOL_NAME: Final = "fetch_careers_page"
BLOCKED_NAMES: Final = frozenset({"linkedin", "lnkd", "licdn", "indeed", "indeedcdn"})
TWO_PART_SUFFIXES: Final = frozenset(
    {
        "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "ltd.uk", "plc.uk", "net.uk", "sch.uk",
        "com.au", "co.nz", "co.jp", "co.in", "com.br",
    }
)  # fmt: skip
REDIRECT_CODES: Final = frozenset({301, 302, 303, 307, 308})
TEXT_TYPES: Final = ("text/html", "text/plain", "application/xhtml+xml")
HTTP_OK: Final = 200
HTTP_CLIENT_ERROR: Final = 400
MAX_URL_CHARS: Final = 500


@dataclass(frozen=True)
class CareersLimits:
    max_bytes: int = 200_000
    max_chars: int = 4_000
    max_redirects: int = 3
    timeout_seconds: float = 10.0
    min_host_interval_seconds: float = 2.0
    max_pages_per_run: int = 5
    max_requests_per_run: int = 12


class CareersArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=MAX_URL_CHARS)


class CareersOut(BaseModel):
    status: str
    reason: str
    untrusted: str


class _Refused(Exception):  # noqa: N818 - control flow inside this module only
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


async def system_resolver(host: str) -> list[str]:
    """Every address the system resolver returns for `host`."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def registrable_domain(host: str) -> str:
    labels = host.lower().rstrip(".").split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in TWO_PART_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def is_blocked_host(host: str) -> bool:
    """LinkedIn and Indeed on any domain: never contacted (CLAUDE.md)."""
    return registrable_domain(host).split(".")[0] in BLOCKED_NAMES


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


class _TextOf(HTMLParser):
    _SKIP: Final = frozenset({"script", "style", "noscript", "template", "svg"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._depth += tag in self._SKIP

    def handle_endtag(self, tag: str) -> None:
        self._depth = max(0, self._depth - (tag in self._SKIP))

    def handle_data(self, data: str) -> None:
        if not self._depth:
            self.parts.append(data)


def _robots_from(lines: list[str]) -> RobotFileParser:
    parser = RobotFileParser()
    parser.parse(lines)
    parser.modified()  # without this `can_fetch` assumes nothing is allowed
    return parser


def page_text(html: str) -> str:
    parser = _TextOf()
    parser.feed(html)
    return " ".join(" ".join(parser.parts).split())


@dataclass
class CareersFetcher:
    """Fetches one page at a time under the rules above. Transport and DNS are injectable."""

    transport: httpx.AsyncBaseTransport | None = None
    resolver: Resolver = system_resolver
    limits: CareersLimits = field(default_factory=CareersLimits)
    clock: Clock = time.monotonic
    user_agent: str = DEFAULT_USER_AGENT
    _robots: dict[str, RobotFileParser] = field(default_factory=dict)
    _last_hit: dict[str, float] = field(default_factory=dict)
    _requests: int = 0
    _pages: int = 0

    async def fetch(self, url: str) -> CareersOut:
        """Fetch `url`; every refusal is a typed reason, never an exception."""
        try:
            text = await self._page(url)
        except _Refused as refusal:
            return CareersOut(status="refused", reason=refusal.reason, untrusted="")
        except (httpx.HTTPError, TimeoutError, OSError):
            return CareersOut(status="failed", reason="fetch_error", untrusted="")
        wrapped = wrap_untrusted(text[: self.limits.max_chars], source=TOOL_NAME)
        return CareersOut(status="ok", reason="", untrusted=wrapped)

    async def _page(self, url: str) -> str:
        if self._pages >= self.limits.max_pages_per_run:
            raise _Refused("page_limit")
        origin = self._checked(url)
        self._pace(origin)
        self._pages += 1
        response, body = await self._get(
            url, origin_domain=registrable_domain(origin), check_robots=True
        )
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if response.status_code != HTTP_OK:
            raise _Refused(f"http_{response.status_code}")
        if kind not in TEXT_TYPES:
            raise _Refused("not_text")
        return page_text(body.decode(response.encoding or "utf-8", errors="replace"))

    def _checked(self, url: str) -> str:
        """The host of a URL that passes the static rules (scheme, credentials, blocked hosts)."""
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            port = parts.port
        except ValueError as exc:
            raise _Refused("bad_url") from exc
        if parts.scheme != "https":
            raise _Refused("not_https")
        if not host or parts.username or parts.password or port not in (None, 443):
            raise _Refused("bad_url")
        if is_blocked_host(host):
            raise _Refused("blocked_host")
        return host

    async def _address(self, host: str) -> str:
        """A checked public address for `host`; all of its addresses must be public."""
        try:
            ipaddress.ip_address(host)
            addresses = [host]
        except ValueError:
            try:
                addresses = await self.resolver(host)
            except (OSError, UnicodeError) as exc:
                raise _Refused("dns_failed") from exc
        if not addresses:
            raise _Refused("dns_failed")
        if not all(is_public(a) for a in addresses):
            raise _Refused("private_address")
        return addresses[0]

    def _pace(self, host: str) -> None:
        """At most one page per host per interval (its robots.txt and redirects ride along)."""
        now = self.clock()
        last = self._last_hit.get(host)
        if last is not None and now - last < self.limits.min_host_interval_seconds:
            raise _Refused("rate_limited")
        self._last_hit[host] = now

    async def _get(
        self, url: str, *, origin_domain: str, check_robots: bool
    ) -> tuple[httpx.Response, bytes]:
        """GET with manual, re-checked, same-domain redirects (robots.txt obeyed per hop)."""
        current = url
        for _ in range(self.limits.max_redirects + 1):
            host = self._checked(current)
            if registrable_domain(host) != origin_domain:
                raise _Refused("cross_domain_redirect")
            if check_robots and not await self._robots_allow(host, current):
                raise _Refused("robots_disallowed")
            response, body = await self._once(current, host)
            if response.status_code not in REDIRECT_CODES:
                return response, body
            location = response.headers.get("location")
            if not location:
                raise _Refused("bad_redirect")
            current = urljoin(current, location)
        raise _Refused("too_many_redirects")

    async def _once(self, url: str, host: str) -> tuple[httpx.Response, bytes]:
        address = await self._address(host)
        if self._requests >= self.limits.max_requests_per_run:
            raise _Refused("request_limit")
        self._requests += 1
        target = httpx.URL(url).copy_with(host=address)
        headers = {"Host": host, "User-Agent": self.user_agent, "Accept": ",".join(TEXT_TYPES)}
        async with httpx.AsyncClient(
            transport=self.transport, timeout=self.limits.timeout_seconds, follow_redirects=False
        ) as client:
            request = client.build_request(
                "GET", target, headers=headers, extensions={"sni_hostname": host}
            )
            response = await client.send(request, stream=True)
            try:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) >= self.limits.max_bytes:
                        break  # the cap: the rest of the page is not read
            finally:
                await response.aclose()
        return response, bytes(body[: self.limits.max_bytes])

    async def _robots_allow(self, host: str, url: str) -> bool:
        if host not in self._robots:
            self._robots[host] = await self._load_robots(host)
        return self._robots[host].can_fetch(self.user_agent, url)

    async def _load_robots(self, host: str) -> RobotFileParser:
        try:
            response, body = await self._get(
                f"https://{host}/robots.txt",
                origin_domain=registrable_domain(host),
                check_robots=False,
            )
        except (httpx.HTTPError, TimeoutError, OSError):
            return _robots_from(["User-agent: *", "Disallow: /"])  # unreadable: do not fetch
        if response.status_code in (401, 403) or response.status_code >= 500:
            return _robots_from(["User-agent: *", "Disallow: /"])
        if response.status_code >= HTTP_CLIENT_ERROR:
            return _robots_from([])  # no robots.txt (404, 410): everything is allowed
        return _robots_from(body.decode("utf-8", errors="replace").splitlines())


def careers_tools(fetcher: CareersFetcher, *, enabled: bool) -> list[Tool]:
    """`fetch_careers_page` (effect `read`) when enabled; nothing otherwise."""
    if not enabled:
        return []

    async def fetch(args: CareersArgs) -> CareersOut:
        return await fetcher.fetch(args.url)

    return [
        make_tool(
            TOOL_NAME,
            "Read the text of one public HTTPS careers page. Refuses private addresses, other "
            "domains, LinkedIn and Indeed, and pages robots.txt disallows.",
            "read",
            CareersArgs,
            CareersOut,
            fetch,
        )
    ]
