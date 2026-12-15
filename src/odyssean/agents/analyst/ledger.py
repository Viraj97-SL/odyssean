"""The ledger of numbers a run's tools returned, keyed by reference id (FR-42, FR-43).

Every figure a tool returns is registered here as an atom with a `Decimal` value, so the checker
and `calc` work on exact numbers. A suppressed cell is registered only as a suppressed reference
and its label; it has no atom, so nothing can be computed from it.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final, Literal

Unit = Literal["count", "share", "percent", "pp", "gbp", "number"]
REF_PREFIXES: Final = ("r", "d", "c")  # cell, comparison, calculation
MIN_LABEL_CHARS: Final = 2


@dataclass(frozen=True)
class Quantity:
    """One tool-returned number. `change` marks a signed difference (direction words check it)."""

    number: Decimal
    unit: Unit
    change: bool = False


def make_ref(prefix: str, *parts: object) -> str:
    """A stable reference id: the same coordinates give the same id in every run."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:8]}"


def to_decimal(value: float | int) -> Decimal:
    """Exact decimal of a float's shortest repr, so 0.1 is 0.1 and not its binary neighbour."""
    return Decimal(str(value))


@dataclass
class Ledger:
    """Atoms (`ref.suffix` -> number), groups (`ref` -> its atoms) and what was withheld."""

    atoms: dict[str, Quantity] = field(default_factory=dict)
    groups: dict[str, tuple[str, ...]] = field(default_factory=dict)
    suppressed_refs: set[str] = field(default_factory=set)
    suppressed_labels: set[str] = field(default_factory=set)

    def register(self, ref: str, atoms: Mapping[str, Quantity]) -> None:
        """Record a reference and its figures; `atoms` is keyed by suffix ('' is the ref itself)."""
        names = []
        for suffix, quantity in atoms.items():
            name = f"{ref}.{suffix}" if suffix else ref
            self.atoms[name] = quantity
            names.append(name)
        self.groups[ref] = tuple(names)

    def withhold(self, ref: str, labels: tuple[str | None, ...]) -> None:
        """Record a suppressed cell: its reference and label, never a figure."""
        self.suppressed_refs.add(ref)
        self.suppressed_labels.update(
            label.casefold() for label in labels if label and len(label) >= MIN_LABEL_CHARS
        )

    def figures(self, ref: str) -> tuple[Quantity, ...] | None:
        """The figures a citation of `ref` covers, or None when the id is unknown."""
        if ref in self.groups:
            return tuple(self.atoms[name] for name in self.groups[ref])
        if ref in self.atoms:
            return (self.atoms[ref],)
        return None

    def single(self, ref: str) -> Decimal | None:
        """The one number behind `ref` (an atom, or a group with exactly one atom)."""
        found = self.figures(ref)
        return found[0].number if found is not None and len(found) == 1 else None

    def operands(self) -> dict[str, Decimal]:
        """Every referable number by id, for `calc`."""
        out = {name: q.number for name, q in self.atoms.items()}
        for ref, names in self.groups.items():
            if len(names) == 1:
                out.setdefault(ref, self.atoms[names[0]].number)
        return out

    def all_figures(self) -> tuple[Quantity, ...]:
        return tuple(self.atoms.values())
