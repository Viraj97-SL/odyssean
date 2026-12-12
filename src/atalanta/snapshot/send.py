"""Build the `OutgoingEmail` from a published snapshot directory (FR-41, T68)."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from atalanta.delivery.models import OutgoingEmail
from atalanta.domain.errors import ConfigurationError
from atalanta.snapshot.publish import (
    CHARTS_DIRNAME,
    ENCODING,
    HTML_FILENAME,
    SUBJECT_FILENAME,
    TEXT_FILENAME,
)
from atalanta.snapshot.render import RenderedSnapshot, build_email

SNAPSHOTS_DIRNAME: Final = "snapshots"
ATTACHED_SIZE: Final = "portrait"


def snapshot_root(data_dir: Path) -> Path:
    return data_dir / SNAPSHOTS_DIRNAME


def find_snapshot_dir(data_dir: Path, week: str | None) -> Path:
    """The directory of `week`, or the newest built week when none is named."""
    root = snapshot_root(data_dir)
    if week is not None:
        chosen = root / week
    else:
        built = sorted(p for p in root.glob("*") if p.is_dir() and not p.name.startswith("."))
        if not built:
            raise ConfigurationError("no snapshot has been built yet; run `snapshot build` first")
        chosen = built[-1]
    if not (chosen / HTML_FILENAME).is_file():
        raise ConfigurationError(f"no built snapshot at {chosen}; run `snapshot build` first")
    return chosen


def load_email(snapshot_dir: Path, recipients: list[str]) -> OutgoingEmail:
    """Read the built bodies and the portrait charts back into an `OutgoingEmail`."""
    rendered = RenderedSnapshot(
        subject=(snapshot_dir / SUBJECT_FILENAME).read_text(encoding=ENCODING).strip(),
        html=(snapshot_dir / HTML_FILENAME).read_text(encoding=ENCODING),
        text=(snapshot_dir / TEXT_FILENAME).read_text(encoding=ENCODING),
        linkedin="",
    )
    pngs = {
        p.name: p.read_bytes()
        for p in sorted((snapshot_dir / CHARTS_DIRNAME).glob(f"*_{ATTACHED_SIZE}.png"))
    }
    return build_email(rendered, pngs, recipients)
