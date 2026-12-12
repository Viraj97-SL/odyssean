"""Reader-facing names for enum values such as `ml_engineer` (charts, email and LinkedIn text)."""

from __future__ import annotations

from typing import Final

_SPECIAL: Final = {"ml": "ML", "ai": "AI", "mlops": "MLOps", "uk": "UK", "gb": "GB"}


def display_label(raw: str) -> str:
    """`ml_engineer` becomes `ML engineer`; labels that are already prose are left alone."""
    if "_" not in raw and raw.lower() not in _SPECIAL:
        return raw
    words = raw.replace("_", " ").split()
    shown = [_SPECIAL.get(w.lower(), w) for w in words]
    first = shown[0] if shown[0] in _SPECIAL.values() else shown[0].capitalize()
    return " ".join([first, *shown[1:]])
