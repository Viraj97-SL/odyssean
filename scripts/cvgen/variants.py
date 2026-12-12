"""Deterministic persona variants, so the eval sets have more than three distinct CVs (C09).

Variant 0 is the C07 persona itself. Variants 1 and up keep the skills, bullets and education of
their base but get another invented name and identifiers (still inside the fiction-reserved
ranges of `metrics.personas.CANARY_RULES`), another city and role dates shifted by `n` months.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Final

from atalanta.metrics.personas import PERSONAS, PersonaSpec, RoleSpec

VARIANT_SUFFIX: Final = re.compile(r"-v\d+$")
_NAMES: Final = (
    ("Tamsin Corbel", "Idris Vane", "Odette Marsh"),
    ("Lorcan Fenwick", "Sable Hartigan", "Perrin Oakes"),
    ("Wynne Ashdown", "Corin Blythe", "Maren Doyle"),
)
_CITIES: Final = ("Leeds", "Bristol", "Glasgow", "Cardiff")
_DOMAINS: Final = ("com", "org", "net")


def base_persona_id(persona_id: str) -> str:
    """`persona-ds-mid-v2` becomes `persona-ds-mid`."""
    return VARIANT_SUFFIX.sub("", persona_id)


def _shift(month: str, by: int) -> str:
    year, mon = (int(part) for part in month.split("-"))
    index = year * 12 + (mon - 1) + by
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _shift_role(role: RoleSpec, by: int) -> RoleSpec:
    start, end = _shift(role.start, by), _shift(role.end, by) if role.end else None
    return replace(role, start=start, end=end)


def _phone(phone: str, n: int) -> str:
    return f"{phone[:-3]}{(int(phone[-3:]) + 211 * n) % 1000:03d}"


def _address(address: str, n: int) -> str:
    number, rest = address.split(" ", 1)
    return f"{(int(number) + 9 * n) % 99 + 1} {rest}"


def variant(persona: PersonaSpec, n: int) -> PersonaSpec:
    """Variant `n` of a C07 persona; `n == 0` returns the persona unchanged."""
    if n == 0:
        return persona
    index = [p.persona_id for p in PERSONAS].index(persona.persona_id)
    name = _NAMES[n - 1][index]
    first, last = name.lower().split()
    return replace(
        persona,
        persona_id=f"{persona.persona_id}-v{n}",
        name=name,
        email=f"{first}.{last}@example.{_DOMAINS[(index + n) % 3]}",
        phone=_phone(persona.phone, n),
        address=_address(persona.address, n),
        postcode=f"ZZ{20 + index * 3 + n} {n}XX",
        city=_CITIES[(index + n) % len(_CITIES)],
        ni_number=f"QQ {41 + n * 7 + index:02d} {52 + n * 3:02d} {63 + n:02d} {'ABCD'[n % 4]}",
        linkedin=f"https://www.linkedin.com/in/synthetic-{first}-{last}",
        roles=tuple(_shift_role(role, n) for role in persona.roles),
    )


def persona_variants(count: int = 2) -> list[PersonaSpec]:
    """Every persona with variants 0 .. count-1, personas first-major."""
    return [variant(persona, n) for persona in PERSONAS for n in range(count)]
