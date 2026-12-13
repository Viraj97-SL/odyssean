"""Load the shipped line model and build per-CV hooks (EXP-018). Opt-in; never downloads.

`features.cv_ml_hooks` (default off) switches this on. The model is `models/line_logreg.json`,
refused unless its SHA-256 matches `models/manifest.json`. Only the add-only line classifier is
shipped: the CRF and the NER arms did not beat the rules (see docs/experiments/EXP-018.md).
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from odyssean.cv.ml.dataset import split_lines
from odyssean.cv.ml.line_model import JsonLogReg, load_logreg_json
from odyssean.cv.ml.runtime import DocContext, MlHooks, build_context

MODELS_DIR: Final = Path(__file__).with_name("models")


class ModelIntegrityError(RuntimeError):
    """The shipped model file differs from its manifest."""


@lru_cache(maxsize=1)
def shipped_line_model(directory: Path = MODELS_DIR) -> JsonLogReg:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    path = directory / manifest["file"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ModelIntegrityError(f"{path.name}: checksum differs from the manifest")
    return load_logreg_json(path)


def context_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Sandbox job `ml_line_probs`: `{"path", "text"}` in, per-line class probabilities out.

    The PDF is read here, inside the sandbox child, like every other read of an untrusted file."""
    text = str(payload["text"])
    context = build_context(text, Path(payload["path"]).read_bytes(), shipped_line_model())
    return {"probs": context.probs}


def hooks_from_probs(text: str, probs: list[dict[str, float] | None]) -> MlHooks:
    """Add-only line-classifier hooks from the probabilities the sandbox job returned."""
    texts, starts, inner = split_lines(text)
    if len(probs) != len(texts):
        raise ValueError("the probabilities do not match the lines of the text")
    by_start: dict[int, int] = {}
    for index, (raw_start, stripped_start) in enumerate(zip(starts, inner, strict=True)):
        by_start[raw_start] = index
        by_start.setdefault(stripped_start, index)
    return MlHooks(DocContext(texts, probs, by_start), heading_mode="add", veto=False)
