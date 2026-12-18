"""Pre-registration: the decision-rule section of an EXP document is fixed before any run.

A results record carries the SHA-256 of that section as it stood at run time (FR-20). The check
fails when the section in the current document no longer hashes to the recorded value.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Final

DECISION_HEADING: Final = "Metrics and decision rule"
_HEADING: Final = re.compile(r"^##\s+(?P<title>.+?)\s*$", re.MULTILINE)


class PreregistrationError(Exception):
    """The decision-rule section is missing, empty or changed after results exist."""


def extract_section(text: str, title_prefix: str) -> str:
    """The body of the `## <title_prefix>...` section, up to the next `## ` heading, stripped."""
    normalised = text.replace("\r\n", "\n")
    headings = list(_HEADING.finditer(normalised))
    for index, match in enumerate(headings):
        if match.group("title").startswith(title_prefix):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(normalised)
            return normalised[match.end() : end].strip()
    raise PreregistrationError(f"no section starting with {title_prefix!r}")


def decision_rule_hash(exp_text: str) -> str:
    """SHA-256 of the decision-rule section; refuses an empty section."""
    section = extract_section(exp_text, DECISION_HEADING)
    if not section:
        raise PreregistrationError("the decision-rule section is empty")
    return hashlib.sha256(section.encode("utf-8")).hexdigest()


def check_decision_rule_unchanged(recorded_hash: str, exp_text: str) -> None:
    """Raise unless the document's decision-rule section still hashes to `recorded_hash`."""
    current = decision_rule_hash(exp_text)
    if current != recorded_hash:
        raise PreregistrationError(
            "the decision-rule section changed after results exist "
            f"(recorded {recorded_hash[:12]}, now {current[:12]}); "
            "supersede the experiment instead of editing it"
        )


def find_results_files(root: Path) -> list[Path]:
    """Frozen results files `<root>/<set>/results/EXP-*.json` and `<root>/human/<set>/results/`."""
    return sorted([*root.glob("*/results/EXP-*.json"), *root.glob("human/*/results/EXP-*.json")])


def _manifests(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, dict) and isinstance(data.get("manifest"), dict):
        return [data["manifest"]]
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        found = [r["manifest"] for r in data["records"] if isinstance(r, dict) and "manifest" in r]
        if found:
            return found
    raise PreregistrationError("results file holds no manifest")


def check_results_file(results_path: Path, exp_path: Path) -> None:
    """Every manifest in the results file must carry a rule hash that matches the EXP document."""
    try:
        data = json.loads(results_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PreregistrationError(f"cannot read results file {results_path.name}") from exc
    exp_text = exp_path.read_text(encoding="utf-8")
    for manifest in _manifests(data):
        recorded = manifest.get("decision_rule_hash")
        if not isinstance(recorded, str) or not recorded:
            raise PreregistrationError(
                f"{results_path.name}: a manifest lacks decision_rule_hash, so the rule cannot "
                "be verified"
            )
        check_decision_rule_unchanged(recorded, exp_text)
