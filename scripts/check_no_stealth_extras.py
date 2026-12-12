"""Fail if stealth tooling is installed or locked (ADR-0003 condition 3, THREAT_MODEL T-30, 7.2).

`ats-scrapers` has extras (`scrapers`, `all`) that pull in `cloakbrowser` (stealth Chromium) and
`httpcloak` (TLS impersonation). Both are banned outright, and so is any dependency edge from
`ats-scrapers` to `playwright`. Run in CI on the full and the base install; stdlib only.
"""

from __future__ import annotations

import sys
import tomllib
from importlib.metadata import distributions
from pathlib import Path
from typing import Any, Final

BANNED: Final = frozenset({"cloakbrowser", "httpcloak"})
BANNED_FOR_ATS_SCRAPERS: Final = frozenset({"playwright"})
LOCK_FILE: Final = Path(__file__).resolve().parents[1] / "uv.lock"


def _norm(name: str) -> str:
    return name.lower().replace("_", "-")


def installed_problems(installed: set[str]) -> list[str]:
    names = {_norm(n) for n in installed}
    return [
        f"{name} is installed (stealth tooling is banned, ADR-0003)"
        for name in sorted(BANNED & names)
    ]


def lock_problems(lock_text: str) -> list[str]:
    packages: list[dict[str, Any]] = tomllib.loads(lock_text).get("package", [])
    problems = [
        f"{pkg['name']} is in uv.lock (stealth tooling is banned, ADR-0003)"
        for pkg in packages
        if _norm(pkg["name"]) in BANNED
    ]
    for pkg in packages:
        if _norm(pkg["name"]) != "ats-scrapers":
            continue
        direct = {_norm(dep["name"]) for dep in pkg.get("dependencies", [])}
        problems += [
            f"ats-scrapers depends on {name} in uv.lock (extras must not be installed)"
            for name in sorted(BANNED_FOR_ATS_SCRAPERS & direct)
        ]
    return problems


def find_problems() -> list[str]:
    names = {d.metadata["Name"] for d in distributions() if d.metadata["Name"]}
    problems = installed_problems(names)
    if LOCK_FILE.exists():
        problems += lock_problems(LOCK_FILE.read_text(encoding="utf-8"))
    return problems


def main() -> int:
    problems = find_problems()
    for problem in problems:
        sys.stderr.write(f"error: {problem}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
