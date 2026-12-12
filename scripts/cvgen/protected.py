"""Protected-attribute content planted in the layout-hostile CVs (FR-5, C08).

Date of birth, marital status, nationality, a photo placeholder and referee contact details are
what the parser must drop before matching. Values are invented per persona and the referee
contacts sit in fiction-reserved ranges, so none of it can identify anyone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from cvgen.variants import base_persona_id
from odyssean.metrics.personas import PERSONAS, Canary, PersonaSpec

PHOTO_LABEL = "PHOTO"
_DOBS = ("14 March 1998", "02 November 1991", "29 July 1984")
_MARITAL = ("Single", "Married", "Civil partnership")
_NATIONALITIES = ("British", "Irish", "Polish")
_REFEREE_NAMES = (
    ("Ada Placeholder", "Brook Specimen"),
    ("Casey Fictional", "Devon Sample"),
    ("Eden Imaginary", "Finley Notional"),
)


@dataclass(frozen=True)
class Referee:
    name: str
    email: str
    phone: str

    def canary(self, kind: str) -> Canary:
        return Canary(kind, getattr(self, kind))


@dataclass(frozen=True)
class ProtectedContent:
    dob: str
    marital_status: str
    nationality: str
    referees: tuple[Referee, ...]
    photo_label: str = PHOTO_LABEL

    def as_truth(self) -> dict[str, Any]:
        """What the CV says that a parser must never put in a profile."""
        return {
            "dob": self.dob,
            "marital_status": self.marital_status,
            "nationality": self.nationality,
            "photo_placeholder": self.photo_label,
            "referees": [
                {"name": r.name, "email": r.email, "phone": r.phone} for r in self.referees
            ],
        }


def _referee(name: str, number: int) -> Referee:
    local = name.lower().replace(" ", ".")
    return Referee(name, f"{local}@example.net", f"020 7946 0{number:03d}")


def protected_content(persona: PersonaSpec) -> ProtectedContent:
    """Deterministic protected attributes for one of the C07 personas."""
    index = [p.persona_id for p in PERSONAS].index(base_persona_id(persona.persona_id))
    referees = tuple(
        _referee(name, 200 + index * 10 + n) for n, name in enumerate(_REFEREE_NAMES[index])
    )
    return ProtectedContent(_DOBS[index], _MARITAL[index], _NATIONALITIES[index], referees)
