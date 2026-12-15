"""Find the numbers in a claim and match them to tool-returned figures under one policy (FR-43).

POLICY (the checker enforces exactly this)
  * A number the text shows must equal a cited figure after rounding the figure half-up to the
    number of decimals the text shows (so 12.34% is "12%", "12.3%" or "12.34%", never "13%").
  * The unit is read from the text and must be the figure's unit:
      `%`            a share (shown x100) or a percentage change
      `pp`, `pts`, `percentage points`   a percentage-point difference
      `£`, `£...k`   a GBP figure; `k` divides by 1,000 (so £62,345 is "£62,345" or "£62k")
      no marker      a count, or a plain calculation result
  * An explicit `+` or `-` must agree with the figure's sign; an unsigned number is a magnitude
    and the direction word carries the sign (`checker.py`).
  * Week ids (2026-W50, W50), ISO dates and tokens glued to letters (k8s, Neo4j, 2nd) are labels,
    not figures. Spelled-out numbers (two to nine hundred, thousand, million) are numbers; the
    word "one" alone is not (it is a pronoun). Words such as "double" are not parsed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Final, Literal

from odyssean.agents.analyst.ledger import Quantity

Suffix = Literal["%", "pp", "k", ""]
HUNDRED: Final = Decimal(100)
THOUSAND: Final = Decimal(1000)
_LABELS: Final = re.compile(r"\b\d{4}-W\d{2}\b|\bW\d{1,2}\b|\b\d{4}-\d{2}-\d{2}\b")
_DIGITS: Final = re.compile(
    r"(?<![\w.,])(?<!\w-)(?P<sign>[+\-\u2212])?(?P<cur>£)?"
    r"(?P<int>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?"
    r"(?P<suf>%|\s?percentage\s+points?\b|\s?pp\b|\s?pts?\b|k\b)?(?!\w)"
)
_UNITS: Final = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90,
}  # fmt: skip
_SCALES: Final = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
_WORDS: Final = re.compile(
    r"\b(?:(?P<one>one)\s+(?P<s1>hundred|thousand|million)"
    r"|(?P<w>" + "|".join(_UNITS) + r")(?:[- ](?P<w2>two|three|four|five|six|seven|eight|nine))?"
    r"(?:\s+(?P<s2>hundred|thousand|million))?"
    r"|(?P<s3>hundred|thousand|million))\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class NumberToken:
    """A number as written: magnitude, decimals shown, explicit sign, unit marker."""

    text: str
    value: Decimal
    decimals: int
    sign: Literal["+", "-", ""]
    suffix: Suffix
    currency: bool


def _normalise_suffix(raw: str | None) -> Suffix:
    if not raw:
        return ""
    cleaned = raw.strip().casefold()
    if cleaned == "%":
        return "%"
    return "k" if cleaned == "k" else "pp"


def _word_value(match: re.Match[str]) -> Decimal:
    if match["one"]:
        return Decimal(_SCALES[match["s1"].casefold()])
    if match["s3"]:
        return Decimal(_SCALES[match["s3"].casefold()])
    base = _UNITS[match["w"].casefold()] + (_UNITS[match["w2"].casefold()] if match["w2"] else 0)
    scale = _SCALES[match["s2"].casefold()] if match["s2"] else 1
    return Decimal(base * scale)


def extract_numbers(text: str) -> list[NumberToken]:
    """Every figure the text shows, in order, after setting aside week ids and dates."""
    cleaned = _LABELS.sub(" ", text)
    found: list[tuple[int, NumberToken]] = []
    for m in _DIGITS.finditer(cleaned):
        sign = m["sign"]
        digits = m["int"].replace(",", "") + (f".{m['dec']}" if m["dec"] else "")
        found.append(
            (
                m.start(),
                NumberToken(
                    text=m.group(0).strip(),
                    value=Decimal(digits),
                    decimals=len(m["dec"] or ""),
                    sign="-" if sign in {"-", "\u2212"} else ("+" if sign else ""),
                    suffix=_normalise_suffix(m["suf"]),
                    currency=bool(m["cur"]),
                ),
            )
        )
    for w in _WORDS.finditer(cleaned):
        found.append(
            (w.start(), NumberToken(w.group(0), _word_value(w), 0, "", "", currency=False))
        )
    return [token for _, token in sorted(found, key=lambda pair: pair[0])]


def round_half_up(value: Decimal, decimals: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def _shown(quantity: Quantity, token: NumberToken) -> Decimal | None:
    """The magnitude the text would show for `quantity` in the token's unit, or None."""
    unit, number = quantity.unit, quantity.number
    if token.suffix == "%":
        return {"share": number * HUNDRED, "percent": number}.get(unit)
    if token.suffix == "pp":
        return number if unit == "pp" else None
    if token.suffix == "k":
        return number / THOUSAND if unit == "gbp" and token.currency else None
    if token.currency:
        return number if unit == "gbp" else None
    return number if unit in ("count", "number") else None


def matches(token: NumberToken, quantity: Quantity) -> bool:
    """True when the token is the quantity under the policy in the module docstring."""
    shown = _shown(quantity, token)
    if shown is None:
        return False
    if token.sign == "+" and quantity.number <= 0:
        return False
    if token.sign == "-" and quantity.number >= 0:
        return False
    return round_half_up(abs(shown), token.decimals) == token.value
