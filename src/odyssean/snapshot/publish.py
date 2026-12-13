"""Turn a built snapshot into files: check, validate, then write atomically (FR-41, FR-42, T68).

Nothing is written unless every check passes. Files go to a temporary sibling directory that is
renamed into place at the end, so a failure at any point leaves no partial output.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from odyssean.domain.errors import OdysseanError
from odyssean.snapshot.attribution import SnapshotNotes
from odyssean.snapshot.charts import Chart, build_charts, render_png
from odyssean.snapshot.models import SnapshotData
from odyssean.snapshot.render import LINKEDIN_FILENAME, RenderedSnapshot, render_snapshot
from odyssean.snapshot.summary import build_sections
from odyssean.snapshot.validate import require_valid

CHARTS_DIRNAME: Final = "charts"
HTML_FILENAME: Final = "email.html"
TEXT_FILENAME: Final = "email.txt"
SUBJECT_FILENAME: Final = "subject.txt"
MANIFEST_FILENAME: Final = "manifest.json"
ENCODING: Final = "utf-8"


class NothingToPublishError(OdysseanError):
    """No section of the snapshot has a figure that clears the cell rule (exit code 3)."""

    exit_code = 3


@dataclass(frozen=True)
class PublishLimits:
    linkedin_chars: int
    salary_divergence_threshold: float


@dataclass(frozen=True)
class Published:
    out_dir: Path
    files: tuple[str, ...]


def require_publishable(data: SnapshotData) -> None:
    """Refuse only when nothing clears the cell rule: no open-role total and no section."""
    if data.n_postings is None and not build_sections(data):
        raise NothingToPublishError(
            f"no section of the {data.week} snapshot has {data.min_cell} or more postings "
            "behind it (ODYSSEAN_SNAPSHOT_MIN_CELL). Nothing was written."
        )


def _texts(rendered: RenderedSnapshot) -> dict[str, str]:
    return {
        HTML_FILENAME: rendered.html,
        TEXT_FILENAME: rendered.text,
        LINKEDIN_FILENAME: rendered.linkedin,
        SUBJECT_FILENAME: rendered.subject,
    }


def _write_all(
    root: Path, rendered: RenderedSnapshot, charts: list[Chart], manifest_json: str | None
) -> tuple[str, ...]:
    (root / CHARTS_DIRNAME).mkdir(parents=True)
    names: list[str] = []
    for name, text in _texts(rendered).items():
        (root / name).write_text(text, encoding=ENCODING, newline="\n")
        names.append(name)
    if manifest_json is not None:
        (root / MANIFEST_FILENAME).write_text(manifest_json, encoding=ENCODING, newline="\n")
        names.append(MANIFEST_FILENAME)
    for chart in charts:
        (root / CHARTS_DIRNAME / chart.filename).write_bytes(render_png(chart.figure))
        names.append(f"{CHARTS_DIRNAME}/{chart.filename}")
    return tuple(sorted(names))


def publish(
    data: SnapshotData,
    notes: SnapshotNotes,
    limits: PublishLimits,
    out_dir: Path,
    *,
    manifest_json: str | None = None,
) -> Published:
    """Render and validate everything, then write `out_dir` in one step."""
    require_publishable(data)
    charts = build_charts(data, notes)
    rendered = render_snapshot(data, notes, limits.linkedin_chars)
    require_valid(data, charts, _texts(rendered), limits.salary_divergence_threshold)
    staging = out_dir.parent / f".{out_dir.name}.partial"
    shutil.rmtree(staging, ignore_errors=True)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    try:
        staging.mkdir()
        files = _write_all(staging, rendered, charts, manifest_json)
        shutil.rmtree(out_dir, ignore_errors=True)
        staging.rename(out_dir)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return Published(out_dir=out_dir, files=files)
