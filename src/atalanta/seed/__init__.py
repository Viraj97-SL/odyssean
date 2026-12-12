"""Bundled employer seed list and the opt-in external seeds (FR-8, R-00 Q8, D5).

The CSV (`employer_seed.csv`, documented in `README.md` next to it) holds only company names and
public ATS board slugs, in the format `atalanta employers import` reads.
"""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path
from typing import Final

from atalanta.seed.external import EXTERNAL_SEEDS, ExternalSeed, selected_external_seeds

SEED_CSV_NAME: Final = "employer_seed.csv"

__all__ = [
    "EXTERNAL_SEEDS",
    "SEED_CSV_NAME",
    "ExternalSeed",
    "seed_path",
    "selected_external_seeds",
]


def seed_path() -> Path:
    """Path of the bundled seed CSV."""
    return Path(str(files("atalanta.seed").joinpath(SEED_CSV_NAME)))
