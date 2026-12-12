"""The snapshot build and send flows shared by `snapshot build|send` and `run --weekly` (T68)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import Engine

from odyssean.cli import wiring
from odyssean.config.settings import Settings
from odyssean.connectors.sponsor_register import SOURCE_ID as SPONSOR_ID
from odyssean.delivery import SendResult, send_email
from odyssean.domain.errors import ConfigurationError
from odyssean.pipeline.reference import REFERENCE_IDS
from odyssean.snapshot.build import assemble_snapshot
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.publish import (
    MANIFEST_FILENAME,
    Published,
    PublishLimits,
    publish,
    require_sample_floor,
)
from odyssean.snapshot.rows import week_label
from odyssean.snapshot.send import find_snapshot_dir, load_email, snapshot_root
from odyssean.snapshot.suppression import MinCell


def default_week(now: date) -> str:
    """The last complete ISO week (its Sunday is the data cut-off)."""
    return week_label(now - timedelta(days=7))


def default_out_dir(settings: Settings, week: str) -> Path:
    return snapshot_root(settings.data_dir) / week


def is_inside(path: Path, parent: Path) -> bool:
    return path.resolve().is_relative_to(parent.resolve())


def build_snapshot(
    settings: Settings,
    engine: Engine,
    *,
    week: str,
    min_cell: MinCell,
    out_dir: Path,
    sources: Sequence[str] | None = None,
) -> Published:
    """Gate, aggregate, apply the low-sample floor, validate and write; nothing on any refusal."""
    registry = wiring.load_registry(settings)
    ids = registry.source_ids()
    policies = [registry.policy(i) for i in ids if i not in REFERENCE_IDS]
    reference = [registry.policy(i) for i in ids if i == SPONSOR_ID]
    with engine.connect() as conn:
        bundle = assemble_snapshot(
            conn,
            policies=policies,
            use=settings.snapshot.use,
            params=SnapshotParams(week=week, min_cell=min_cell),
            today=wiring.today(),
            requested=list(sources) if sources else None,
            reference_policies=reference,
        )
    require_sample_floor(bundle.manifest, settings.snapshot.min_total)
    limits = PublishLimits(
        linkedin_chars=settings.snapshot.linkedin_char_limit,
        salary_divergence_threshold=settings.snapshot.salary_divergence_threshold,
    )
    return publish(
        bundle.data,
        bundle.notes,
        limits,
        out_dir,
        manifest_json=bundle.manifest.model_dump_json(indent=2) + "\n",
    )


def send_snapshot(settings: Settings, snapshot_dir: Path, *, confirm: bool) -> SendResult | None:
    """Send (with `confirm`) or describe (dry-run) the built email; None if nobody to send to."""
    recipients = settings.email.recipient_list
    if not recipients:
        if confirm:
            raise ConfigurationError("email: ODYSSEAN_EMAIL_RECIPIENTS is required to send")
        return None
    message = load_email(snapshot_dir, recipients)
    return send_email(message, settings.email, dry_run=not confirm)


def locate(settings: Settings, week: str | None) -> Path:
    return find_snapshot_dir(settings.data_dir, week)


__all__ = [
    "MANIFEST_FILENAME",
    "build_snapshot",
    "default_out_dir",
    "default_week",
    "is_inside",
    "locate",
    "send_snapshot",
]
