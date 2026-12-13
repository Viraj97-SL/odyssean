"""Rebuild the bundled ESCO and O*NET extracts in `src/odyssean/reference/data/` (FR-12).

Maintainer tool, not part of the runtime. Run it only when a new ESCO or O*NET release should be
adopted, review the diff, and update the manifest it writes. Both sources are fetched politely
(one request per second, an identifying User-Agent) and only small extracts are kept:

- ESCO: skills matching the search terms in `ESCO_QUERIES`, from the public ESCO web service,
  pinned to `ESCO_VERSION`.
- O*NET: Computer and Mathematical occupations (SOC 15-xxxx plus 11-3021) and the technology
  examples listed for them, from the O*NET database CSV files (`ONET_VERSION`).

Usage: uv run python scripts/fetch_reference_data.py [--out DIR]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import httpx

ESCO_VERSION: Final = "v1.2.1"
ESCO_API: Final = "https://ec.europa.eu/esco/api/search"
ESCO_QUERIES: Final = (
    "machine learning", "deep learning", "artificial intelligence", "neural network",
    "natural language processing", "computer vision", "data mining", "data science",
    "statistics", "statistical analysis", "regression", "data visualisation", "big data",
    "data warehouse", "extract transform load", "SQL", "database", "NoSQL", "Python",
    "R", "Java", "C++", "cloud computing", "DevOps", "Docker", "software testing",
    "version control", "application programming interface", "agile", "business intelligence",
    "data modelling", "data quality", "data governance", "data protection", "cyber security",
    "Linux", "algorithm", "probability", "speech recognition", "Hadoop", "Spark",
    "ICT system architecture", "software architecture", "web development", "mathematics",
    "research methodology", "scientific research", "project management", "stakeholder",
)  # fmt: skip
ESCO_RESOURCE_API: Final = "https://ec.europa.eu/esco/api/resource/skill"
ESCO_RELATION_KEYS: Final = (
    "broaderSkill", "narrowerSkill", "hasEssentialSkill", "hasOptionalSkill",
    "isEssentialForSkill", "isOptionalForSkill",
)  # fmt: skip
ESCO_PAGE_SIZE: Final = 50
ESCO_LANGUAGE: Final = "en"

ONET_VERSION: Final = "31.0"
ONET_BASE: Final = "https://www.onetcenter.org/dl_files/database/db_31_0_csv"
ONET_OCCUPATIONS_URL: Final = f"{ONET_BASE}/occupation_data.csv"
ONET_SOFTWARE_URL: Final = f"{ONET_BASE}/software_skills.csv"
ONET_SOC_PREFIXES: Final = ("15-", "11-3021")

PAUSE_SECONDS: Final = 1.0
USER_AGENT: Final = (
    "odyssean-reference-fetch/0.0.1 (maintainer tool; polite, one request per second)"
)
LIST_SEPARATOR: Final = "|"
DATA_DIR: Final = Path(__file__).resolve().parents[1] / "src" / "odyssean" / "reference" / "data"


def _in_scope(soc_code: str) -> bool:
    return soc_code.startswith(ONET_SOC_PREFIXES)


def build_onet_occupations(occupation_csv: str) -> list[dict[str, str]]:
    """Occupations in scope: code and title only (descriptions are not kept)."""
    reader = csv.DictReader(io.StringIO(occupation_csv))
    rows = [
        {"soc_code": r["O*NET-SOC Code"], "title": r["Title"]}
        for r in reader
        if _in_scope(r["O*NET-SOC Code"])
    ]
    return sorted(rows, key=lambda row: row["soc_code"])


def build_onet_software(software_csv: str) -> list[dict[str, str]]:
    """Technology examples used by in-scope occupations, one row per example."""
    categories: dict[str, set[str]] = defaultdict(set)
    occupations: dict[str, set[str]] = defaultdict(set)
    hot: set[str] = set()
    in_demand: set[str] = set()
    for row in csv.DictReader(io.StringIO(software_csv)):
        if not _in_scope(row["O*NET-SOC Code"]):
            continue
        name = row["Workplace Example"].strip()
        categories[name].add(row["Element Name"].strip())
        occupations[name].add(row["O*NET-SOC Code"])
        if row["Hot Technology"] == "Y":
            hot.add(name)
        if row["In Demand"] == "Y":
            in_demand.add(name)
    return [
        {
            "example": name,
            "categories": LIST_SEPARATOR.join(sorted(categories[name])),
            "hot_technology": "Y" if name in hot else "N",
            "in_demand": "Y" if name in in_demand else "N",
            "occupation_count": str(len(occupations[name])),
        }
        for name in sorted(categories, key=str.casefold)
    ]


def esco_row(result: dict[str, object]) -> dict[str, str]:
    """One ESCO search hit (full=true) reduced to the fields the lexicon needs."""
    preferred = result.get("preferredLabel")
    alternative = result.get("alternativeLabel")
    links = result.get("_links")
    skill_types = links.get("hasSkillType") if isinstance(links, dict) else None
    alt_labels = alternative.get(ESCO_LANGUAGE, []) if isinstance(alternative, dict) else []
    type_titles = (
        [str(t.get("title", "")) for t in skill_types if isinstance(t, dict)]
        if isinstance(skill_types, list)
        else []
    )
    return {
        "uri": str(result["uri"]),
        "preferred_label": str(preferred[ESCO_LANGUAGE]) if isinstance(preferred, dict) else "",
        "alt_labels": LIST_SEPARATOR.join(sorted({str(a) for a in alt_labels})),
        "skill_type": LIST_SEPARATOR.join(type_titles),
    }


def label_mentions(row: dict[str, str], query: str) -> bool:
    """True when the query is a whole word or phrase in a label (drops fuzzy search noise)."""
    pattern = re.compile(rf"(?<!\w){re.escape(query)}(?!\w)", re.IGNORECASE)
    labels = [row["preferred_label"], *row["alt_labels"].split(LIST_SEPARATOR)]
    return any(pattern.search(label) for label in labels)


def merge_esco(hits: Iterable[tuple[str, dict[str, object]]]) -> list[dict[str, str]]:
    """Keep hits whose labels mention their query, de-duplicate by URI, sort for stable diffs."""
    unique: dict[str, dict[str, str]] = {}
    for query, hit in hits:
        row = esco_row(hit)
        if row["preferred_label"] and label_mentions(row, query):
            unique[row["uri"]] = row
    return sorted(unique.values(), key=lambda row: (row["preferred_label"].casefold(), row["uri"]))


def fetch_esco(client: httpx.Client, queries: Sequence[str]) -> list[dict[str, str]]:
    hits: list[tuple[str, dict[str, object]]] = []
    for query in queries:
        params: dict[str, str | int] = {
            "language": ESCO_LANGUAGE, "type": "skill", "text": query, "limit": ESCO_PAGE_SIZE,
            "full": "true", "selectedVersion": ESCO_VERSION,
        }  # fmt: skip
        response = client.get(ESCO_API, params=params)
        response.raise_for_status()
        hits.extend((query, hit) for hit in response.json()["_embedded"]["results"])
        time.sleep(PAUSE_SECONDS)
    return merge_esco(hits)


def relation_rows(resource: Mapping[str, object]) -> list[dict[str, str]]:
    """Skill-to-skill links of one ESCO skill resource (C43), unique and sorted for stable diffs."""
    links = resource.get("_links")
    if not isinstance(links, dict):
        return []
    found: dict[tuple[str, str], dict[str, str]] = {}
    for key in ESCO_RELATION_KEYS:
        targets = links.get(key)
        for target in targets if isinstance(targets, list) else []:
            if isinstance(target, dict) and "uri" in target:
                row = {
                    "source_uri": str(resource["uri"]),
                    "relation": key,
                    "target_uri": str(target["uri"]),
                    "target_label": str(target.get("title", "")),
                }
                found[(key, row["target_uri"])] = row
    return [found[k] for k in sorted(found)]


def fetch_esco_relations(client: httpx.Client, uris: Iterable[str]) -> list[dict[str, str]]:
    """One resource request per skill in the extract, one request per second."""
    rows: list[dict[str, str]] = []
    for uri in uris:
        params = {"uri": uri, "language": ESCO_LANGUAGE, "selectedVersion": ESCO_VERSION}
        response = client.get(ESCO_RESOURCE_API, params=params)
        response.raise_for_status()
        rows.extend(relation_rows(response.json()))
        time.sleep(PAUSE_SECONDS)
    return rows


def write_csv(path: Path, rows: list[dict[str, str]]) -> str:
    """Write rows with LF endings and return the file's SHA-256."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_relations_only(out: Path, headers: dict[str, str]) -> int:
    """Fetch relations for the bundled ESCO skills and print the manifest entry."""
    with (out / "esco_skills.csv").open(encoding="utf-8", newline="") as handle:
        uris = [row["uri"] for row in csv.DictReader(handle)]
    with httpx.Client(headers=headers, timeout=60, follow_redirects=True) as client:
        rows = fetch_esco_relations(client, uris)
    digest = write_csv(out / "esco_relations.csv", rows)
    entry = {"esco_relations.csv": {"sha256": digest, "rows": len(rows)}}
    sys.stdout.write(json.dumps(entry, indent=2) + "\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--out", type=Path, default=DATA_DIR)
    parser.add_argument(
        "--relations-only",
        action="store_true",
        help="fetch only esco_relations.csv for the skills already in esco_skills.csv",
    )
    args = parser.parse_args(argv)
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": USER_AGENT}
    if args.relations_only:
        return write_relations_only(out, headers)
    with httpx.Client(headers=headers, timeout=60, follow_redirects=True) as client:
        esco = fetch_esco(client, ESCO_QUERIES)
        occupations = build_onet_occupations(
            client.get(ONET_OCCUPATIONS_URL).raise_for_status().text
        )
        software = build_onet_software(client.get(ONET_SOFTWARE_URL).raise_for_status().text)
    digests = {
        "esco_skills.csv": (write_csv(out / "esco_skills.csv", esco), len(esco)),
        "onet_occupations.csv": (
            write_csv(out / "onet_occupations.csv", occupations),
            len(occupations),
        ),
        "onet_software.csv": (write_csv(out / "onet_software.csv", software), len(software)),
    }
    summary = {
        name: {"sha256": digest, "rows": rows} for name, (digest, rows) in digests.items()
    } | {"retrieved_on": datetime.now(UTC).date().isoformat()}
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
