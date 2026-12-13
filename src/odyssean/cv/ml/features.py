"""Per-line features for the line classifier (EXP-018 arm A1). Pure Python, no model.

Each line of the parser's text becomes a fixed-order vector: layout (font size against the
document body, bold, indent, gap above and below, position on the page), text shape (capital and
digit ratios, length, punctuation), pattern flags (date range, contact details, bullet), lexicon
flags (job-title noun, organisation marker, institution and degree words, section words) and the
same few features of the two lines before and after. Lexicon flags reuse the rule parser's
word lists, so what the model adds is layout and learned weights, not new vocabulary.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.cv.contact import EMAIL, LINKEDIN, PHONE, POSTCODE
from odyssean.cv.dates import find_date_range
from odyssean.cv.extractors import _DEGREE, _INSTITUTION  # shared word lists, not reimplemented
from odyssean.cv.ml.layout import LayoutLine, body_size
from odyssean.cv.sections import HEADING_ALIASES
from odyssean.cv.titles import STRONG_ORGANISATION, WEAK_ORGANISATION, is_title_like

KINDS: Final = ("summary", "experience", "education", "skills", "projects", "referees")
SECTION_WORDS: Final = (
    "experience", "education", "skills", "summary", "profile", "history", "employment", "work",
    "qualifications", "training", "projects", "references", "referees", "publications", "about",
    "objective", "personal", "details", "professional", "career", "academic", "key", "core",
)  # fmt: skip
_BULLET: Final = re.compile(r"^\s*[-*•‣◦⁃∙▪–—·]\s*\S")
_NON_ALNUM: Final = re.compile(r"[^a-z0-9]+")
_WORD: Final = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)
_URL: Final = re.compile(r"https?://|www\.", re.IGNORECASE)
_NEIGHBOUR_REACH: Final = 2
_GAP_CAP: Final = 6.0
_NEIGHBOUR_FEATURES: Final = (
    "size_rel", "bold", "caps_ratio", "has_date", "date_only", "title_like", "bullet",
    "contact_any", "alias_any", "gap_above_rel", "x0_off", "log_words", "name_like", "has_layout",
)  # fmt: skip


@dataclass(frozen=True)
class DocStats:
    """Document-level numbers the line features are measured against."""

    body: float
    max_size: float
    column_min_x0: dict[tuple[int, int], float]


def doc_stats(layout: Sequence[LayoutLine]) -> DocStats:
    mins: dict[tuple[int, int], float] = {}
    for line in layout:
        key = (line.page, line.column)
        mins[key] = min(mins.get(key, line.x0), line.x0)
    return DocStats(
        body=body_size(layout),
        max_size=max((line.size for line in layout), default=10.0),
        column_min_x0=mins,
    )


def _alias_key(text: str) -> str:
    return _NON_ALNUM.sub(" ", text.lower().replace("&", " and ")).strip()


def _shape(text: str) -> dict[str, float]:
    letters = [c for c in text if c.isalpha()]
    words = _WORD.findall(text)
    upper = sum(1 for c in letters if c.isupper())
    capitalised = sum(1 for w in words if w[0].isupper())
    return {
        "log_chars": math.log1p(len(text)),
        "log_words": math.log1p(len(text.split())),
        "caps_ratio": upper / len(letters) if letters else 0.0,
        "title_ratio": capitalised / len(words) if words else 0.0,
        "digit_ratio": sum(c.isdigit() for c in text) / max(len(text), 1),
        "ends_colon": float(text.endswith(":")),
        "ends_period": float(text.endswith(".")),
        "commas": float(min(text.count(","), 4)),
        "bullet": float(bool(_BULLET.match(text))),
    }


def _patterns(text: str) -> dict[str, float]:
    found = find_date_range(text, allow_single_year=True)
    rest = f"{text[: found.begin]}{text[found.finish :]}" if found else text
    contact = (EMAIL, PHONE, POSTCODE, LINKEDIN, _URL)
    flags = [float(bool(p.search(text))) for p in contact]
    return {
        "has_date": float(found is not None),
        "date_only": float(found is not None and not _WORD.search(rest)),
        "email": flags[0],
        "phone": flags[1],
        "postcode": flags[2],
        "linkedin": flags[3],
        "url": flags[4],
        "contact_any": float(any(flags)),
    }


def _lexicon(text: str) -> dict[str, float]:
    key = _alias_key(text)
    kind = HEADING_ALIASES.get(key)
    words = _WORD.findall(text.lower())
    first_two = " ".join(key.split()[:2])
    out = {f"alias_{k}": float(kind == k) for k in KINDS}
    out["alias_any"] = float(kind is not None)
    out["alias_prefix"] = float(
        kind is None
        and bool(words)
        and (words[0] in HEADING_ALIASES or first_two in HEADING_ALIASES)
    )
    out["title_like"] = float(is_title_like(text))
    out["org_strong"] = float(bool(STRONG_ORGANISATION.search(text)))
    out["org_weak"] = float(bool(WEAK_ORGANISATION.search(text)))
    out["institution"] = float(bool(_INSTITUTION.search(text)))
    out["degree"] = float(bool(_DEGREE.search(text)))
    out["sep_bar"] = float(" | " in text)
    out["sep_at"] = float(bool(re.search(r"\s(?:at|@)\s", text)))
    out["sep_dash"] = float(bool(re.search(r"\s[-–—]+\s", text)))
    out["bracketed"] = float("(" in text and ")" in text)
    for word in SECTION_WORDS:
        out[f"w_{word}"] = float(word in words)
    out["section_word_share"] = sum(w in SECTION_WORDS for w in words) / max(len(words), 1)
    return out


def _is_name_like(text: str) -> float:
    words = _WORD.findall(text)
    ok = 2 <= len(words) <= 4 and all(w[0].isupper() for w in words)
    return float(
        ok and not any(c.isdigit() or c in "@:/|" for c in text) and not is_title_like(text)
    )


def _layout(line: LayoutLine | None, stats: DocStats) -> dict[str, float]:
    if line is None:
        return {"has_layout": 0.0}
    left = stats.column_min_x0.get((line.page, line.column), line.x0)
    return {
        "has_layout": 1.0,
        "size_rel": line.size / stats.body,
        "size_is_max": float(line.size >= stats.max_size - 0.01),
        "bold": line.bold,
        "x0_off": min((line.x0 - left) / 36.0, 6.0),
        "x0_rel": line.x0 / line.page_width,
        "x1_rel": line.x1 / line.page_width,
        "top_rel": line.top / line.page_height,
        "page": float(line.page),
        "column": float(line.column),
        "columns": float(line.columns),
        "gap_above_rel": min(line.gap_above / line.size, _GAP_CAP),
        "gap_below_rel": min(line.gap_below / line.size, _GAP_CAP),
    }


def base_features(text: str, line: LayoutLine | None, stats: DocStats) -> dict[str, float]:
    """The features of one line on its own."""
    features = {**_shape(text), **_patterns(text), **_lexicon(text), **_layout(line, stats)}
    features["name_like"] = _is_name_like(text)
    return features


def document_features(
    texts: Sequence[str], lines: Sequence[LayoutLine | None], stats: DocStats
) -> list[dict[str, float]]:
    """Features of every line of a document, with its neighbours' and its place in the text.

    `texts` are the non-empty lines of the parser's text; `lines` the layout line each one matched
    (or None)."""
    base = [base_features(t, line, stats) for t, line in zip(texts, lines, strict=True)]
    first_alias = next((i for i, f in enumerate(base) if f["alias_any"]), len(base))
    total = max(len(base), 1)
    out: list[dict[str, float]] = []
    for index, own in enumerate(base):
        row = dict(own)
        row["pos"] = index / total
        row["before_first_heading"] = float(index < first_alias)
        row["lines_to_heading"] = float(min(first_alias - index, 8)) if index < first_alias else 0.0
        for offset in (-2, -1, 1, 2):
            other = base[index + offset] if 0 <= index + offset < len(base) else None
            for name in _NEIGHBOUR_FEATURES:
                row[f"n{offset:+d}_{name}"] = other[name] if other and name in other else 0.0
            row[f"n{offset:+d}_exists"] = float(other is not None)
        out.append(row)
    return out


def feature_names(rows: Sequence[dict[str, float]]) -> list[str]:
    """A stable column order: every key seen, sorted (missing keys read as 0.0)."""
    return sorted({key for row in rows for key in row})


def to_matrix(rows: Sequence[dict[str, float]], names: Sequence[str]) -> list[list[float]]:
    return [[row.get(name, 0.0) for name in names] for row in rows]
