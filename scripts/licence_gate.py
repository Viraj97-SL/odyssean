"""Licence gate: fail on GPL/AGPL anywhere and on LGPL in runtime dependencies.

Reads the runtime requirement names from stdin (output of
`uv export --no-dev --no-hashes --no-emit-project`) and inspects every installed
distribution. Anything not in the runtime set is treated as a dev tool, where LGPL
is acceptable because it is not distributed with Odyssean. Pinned models are checked too (C86,
T-39): each entry of the model manifest must carry a permissive licence, so a model under the
NVIDIA Open Model Licence, a non-commercial or a GPL licence cannot be pinned. NFR-2, NFR-7, T-08.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from importlib.metadata import distributions
from pathlib import Path

_AGPL_GPL = re.compile(r"(?<![A-Za-z])(A|L)?GPL|General Public License", re.IGNORECASE)
_LESSER = re.compile(r"\bLGPL\b|Lesser General Public", re.IGNORECASE)
DEFAULT_MANIFEST = (
    Path(__file__).resolve().parents[1] / "src" / "odyssean" / "privacy" / "models_manifest.json"
)
# Licences a pinned model may carry (SPDX ids, lower case). Anything else needs a maintainer
# decision and an edit here; "open" in a licence name does not make it permissive.
PERMISSIVE_MODEL_LICENCES = frozenset(
    {"apache-2.0", "mit", "bsd-2-clause", "bsd-3-clause", "isc", "cc0-1.0", "unlicense"}
)
_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    licence: str


@dataclass(frozen=True)
class Finding:
    name: str
    version: str
    licence: str
    reason: str


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_runtime_names(requirements: str) -> set[str]:
    """Extract canonical package names from requirements-style text."""
    names: set[str] = set()
    for line in requirements.splitlines():
        match = _NAME.match(line)
        if match and not line.startswith((" ", "\t", "#", "-")):
            names.add(_canonical(match.group(1)))
    return names


def _judge(package: Package, is_runtime: bool) -> str | None:
    text = package.licence.strip()
    if not text:
        return "no licence metadata; review manually"
    if _LESSER.search(text):
        return "LGPL in a runtime dependency" if is_runtime else None
    if _AGPL_GPL.search(text):
        return "GPL/AGPL is incompatible with Apache-2.0 distribution"
    return None


def check(packages: list[Package], runtime: set[str]) -> list[Finding]:
    """Return findings for packages that violate the licence policy."""
    findings: list[Finding] = []
    for package in packages:
        reason = _judge(package, _canonical(package.name) in runtime)
        if reason:
            findings.append(Finding(package.name, package.version, package.licence, reason))
    return findings


@dataclass(frozen=True)
class ModelEntry:
    model_id: str
    licence: str


def check_models(entries: list[ModelEntry]) -> list[Finding]:
    """Findings for pinned models whose licence is not on the permissive list."""
    return [
        Finding(m.model_id, "model", m.licence, "model licence is not on the permissive list")
        for m in entries
        if m.licence.strip().lower() not in PERMISSIVE_MODEL_LICENCES
    ]


def manifest_models(path: Path) -> list[ModelEntry]:
    """The model ids and licences pinned in a `models_manifest.json`."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return [ModelEntry(str(m["model_id"]), str(m.get("licence", ""))) for m in data["models"]]


def installed_packages() -> list[Package]:
    """Collect name, version and licence text from installed distribution metadata."""
    packages: list[Package] = []
    for dist in distributions():
        meta = dist.metadata
        classifiers = [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
        licence = " ".join(
            filter(None, [meta.get("License-Expression"), meta.get("License"), *classifiers])
        )
        # A long free-text License field (full licence body) is not a short identifier.
        packages.append(Package(meta["Name"], dist.version, licence[:2000]))
    return packages


def main() -> int:
    runtime = parse_runtime_names(sys.stdin.read())
    packages = [p for p in installed_packages() if _canonical(p.name) != "odyssean"]
    findings = check(packages, runtime) + check_models(manifest_models(DEFAULT_MANIFEST))
    for f in findings:
        sys.stdout.write(f"FAIL {f.name} {f.version}: {f.reason} ({f.licence[:80]!r})\n")
    sys.stdout.write(f"licence gate: {len(packages)} packages, {len(findings)} findings\n")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
