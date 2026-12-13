"""`apply doctor`: pinned Playwright and Chromium versions, and a staleness warning (A65, T-50).

Reads only: the installed Playwright version, the Chromium revision that version pins (from its own
`browsers.json`), and which `chromium-<revision>` folders exist in the browsers directory. It never
installs, updates or starts a browser (NFR-6); a missing build is reported with the command the
user may run. The build age is measured from the install marker of the pinned revision, a proxy for
"how long since the browser was last refreshed", compared with the pin cadence (quarterly, from the
ToS review runbook).
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Final, Literal

PIN_CADENCE_DAYS: Final = 90
PLAYWRIGHT_MIN: Final = (1, 66)
PLAYWRIGHT_MAX_MAJOR: Final = 1
INSTALL_MARKER: Final = "INSTALLATION_COMPLETE"
INSTALL_HINT: Final = "playwright install chromium"
Level = Literal["ok", "warn", "error"]


@dataclass(frozen=True)
class BrowserFacts:
    playwright_version: str | None
    pinned_revision: str | None
    pinned_browser_version: str | None
    installed_revisions: tuple[str, ...]
    installed_at: datetime | None  # install marker time of the pinned revision


@dataclass(frozen=True)
class Finding:
    level: Level
    code: str
    message: str


@dataclass(frozen=True)
class DoctorReport:
    facts: BrowserFacts
    findings: tuple[Finding, ...]

    @property
    def has_errors(self) -> bool:
        return any(f.level == "error" for f in self.findings)

    def as_dict(self) -> dict[str, object]:
        return {
            "playwright_version": self.facts.playwright_version,
            "pinned_chromium_revision": self.facts.pinned_revision,
            "pinned_chromium_version": self.facts.pinned_browser_version,
            "installed_revisions": list(self.facts.installed_revisions),
            "installed_at": self.facts.installed_at.isoformat()
            if self.facts.installed_at
            else None,
            "findings": [
                {"level": f.level, "code": f.code, "message": f.message} for f in self.findings
            ],
        }


def _installed_playwright() -> str | None:
    try:
        return metadata.version("playwright")
    except metadata.PackageNotFoundError:
        return None


def pinned_chromium() -> tuple[str | None, str | None]:
    """The Chromium revision and browser version the installed Playwright pins."""
    try:
        import playwright
    except ImportError:
        return None, None
    path = Path(playwright.__file__).parent / "driver" / "package" / "browsers.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    for entry in data.get("browsers", []):
        if entry.get("name") == "chromium":
            return str(entry.get("revision")), str(entry.get("browserVersion"))
    return None, None


def default_browsers_dir() -> Path:
    """Where Playwright keeps browsers (honours PLAYWRIGHT_BROWSERS_PATH)."""
    override = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if override and override != "0":
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        return Path(base) / "ms-playwright"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "ms-playwright"


def _revisions(browsers_dir: Path) -> tuple[str, ...]:
    if not browsers_dir.is_dir():
        return ()
    found = [
        p.name.removeprefix("chromium-")
        for p in browsers_dir.glob("chromium-*")
        if p.is_dir() and p.name.removeprefix("chromium-").isdigit()
    ]
    return tuple(sorted(found))


def collect_facts(browsers_dir: Path | None = None) -> BrowserFacts:
    """Gather the facts; reads the filesystem and package metadata only."""
    directory = browsers_dir if browsers_dir is not None else default_browsers_dir()
    revision, version = pinned_chromium()
    installed_at: datetime | None = None
    if revision is not None:
        marker = directory / f"chromium-{revision}" / INSTALL_MARKER
        if marker.is_file():
            installed_at = datetime.fromtimestamp(marker.stat().st_mtime, tz=UTC)
    return BrowserFacts(
        _installed_playwright(), revision, version, _revisions(directory), installed_at
    )


def _parse_version(text: str) -> tuple[int, int] | None:
    parts = text.split(".")
    if len(parts) < 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return None
    return int(parts[0]), int(parts[1])


def _playwright_findings(facts: BrowserFacts) -> list[Finding]:
    if facts.playwright_version is None:
        return [
            Finding(
                "error",
                "playwright_missing",
                "Playwright is not installed: install the `apply` extra.",
            )
        ]
    parsed = _parse_version(facts.playwright_version)
    if parsed is None or parsed < PLAYWRIGHT_MIN or parsed[0] > PLAYWRIGHT_MAX_MAJOR:
        return [
            Finding(
                "warn",
                "playwright_unpinned",
                f"Playwright {facts.playwright_version} is outside the pinned range >=1.66,<2.",
            )
        ]
    return []


def _browser_findings(facts: BrowserFacts, now: datetime) -> list[Finding]:
    if facts.pinned_revision is None:
        return []
    if facts.pinned_revision not in facts.installed_revisions or facts.installed_at is None:
        others = ", ".join(facts.installed_revisions) or "none"
        return [
            Finding(
                "error",
                "browser_missing",
                f"Chromium revision {facts.pinned_revision} is not installed (found: {others}). "
                f"Run `{INSTALL_HINT}` yourself; the doctor never installs anything.",
            )
        ]
    age = (now - facts.installed_at).days
    if age > PIN_CADENCE_DAYS:
        return [
            Finding(
                "warn",
                "browser_stale",
                f"The browser build was installed {age} days ago (cadence {PIN_CADENCE_DAYS}). "
                f"Update Playwright and run `{INSTALL_HINT}` when you are ready.",
            )
        ]
    return [
        Finding("ok", "browser_ok", f"Chromium {facts.pinned_revision} installed {age} days ago.")
    ]


def evaluate(facts: BrowserFacts, now: datetime) -> DoctorReport:
    """Pure judgement over the facts."""
    findings = [*_playwright_findings(facts), *_browser_findings(facts, now)]
    if not findings:
        findings.append(Finding("ok", "pin_ok", "Playwright is inside the pinned range."))
    return DoctorReport(facts, tuple(findings))


def render(report: DoctorReport) -> str:
    """Human-readable report."""
    facts = report.facts
    lines = [
        f"Playwright: {facts.playwright_version or 'not installed'}",
        f"Pinned Chromium: revision {facts.pinned_revision or '?'} "
        f"(browser {facts.pinned_browser_version or '?'})",
        f"Installed revisions: {', '.join(facts.installed_revisions) or 'none'}",
    ]
    lines += [f"[{f.level}] {f.message}" for f in report.findings]
    return "\n".join(lines)


def run_doctor(now: datetime | None = None, browsers_dir: Path | None = None) -> DoctorReport:
    return evaluate(collect_facts(browsers_dir), now or datetime.now(UTC))
