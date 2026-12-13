"""Traditional ML for CV parsing and name finding (EXP-018). Opt-in, CPU only, no deep learning.

Everything here needs the `cv-ml-lite` extra (scikit-learn, python-crfsuite, spaCy and the pinned
`en_core_web_sm` wheel); nothing in the base install imports it. `odyssean.cv.hooks` is the only
place the rule parser meets this package, and its hooks are off unless a caller installs them.
"""

from __future__ import annotations

import importlib.util
from typing import Final

REQUIRED_MODULES: Final = ("pdfplumber", "sklearn", "pycrfsuite", "spacy")


def extra_available() -> bool:
    """True when every module of the `cv-ml-lite` extra can be imported."""
    return all(importlib.util.find_spec(name) is not None for name in REQUIRED_MODULES)
