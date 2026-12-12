"""The default stage order and the offline rebuild (FR-28, FR-30).

Live runs use `build_stages`: normalise, dedup, lifecycle, enrich. `process_offline` rebuilds the
downstream layers from stored data with no network and no connector: from `raw` it re-normalises
the retained raw rows into an empty clean layer; from `clean` it only rebuilds the curated layer.
Both then re-run dedup and enrichment; the curated result depends only on the stored data and
the settings, so a rebuild is identical (AC-28). Lifecycle (closing vanished jobs) needs a live
fetch and is not run offline; a rebuild from raw resets `closed_at`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Engine

from odyssean.config.settings import Settings
from odyssean.dedup.audit import run_dedup
from odyssean.dedup.lifecycle import LifecycleStage
from odyssean.dedup.stage import DedupStage
from odyssean.enrich.stage import EnrichStage, enrich_pending
from odyssean.normalise.store import NormaliseCounts, rebuild_clean_from_raw
from odyssean.pipeline.stage import NormaliseStage, Stage
from odyssean.storage.layers import Layer, clear_layer

ProcessFrom = Literal["raw", "clean"]


def build_stages(settings: Settings, uk_sources: frozenset[str] = frozenset()) -> list[Stage]:
    """Normalise, dedup, lifecycle, enrich: the order a run executes them in."""
    return [
        NormaliseStage(settings),
        DedupStage(settings.dedup),
        LifecycleStage(),
        EnrichStage(settings.salary, uk_sources),
    ]


@dataclass(frozen=True)
class ProcessResult:
    """What an offline rebuild did."""

    from_layer: ProcessFrom
    normalised: int
    deduped_jobs: int
    merged: int
    enriched: int


def process_offline(
    engine: Engine,
    settings: Settings,
    from_layer: ProcessFrom = "raw",
    uk_sources: frozenset[str] = frozenset(),
) -> ProcessResult:
    """Rebuild the layers above `from_layer` in one transaction (all or nothing)."""
    with engine.begin() as conn:
        normalised: NormaliseCounts | None = None
        if from_layer == "raw":
            clear_layer(conn, Layer.CLEAN)
            normalised = rebuild_clean_from_raw(
                conn, description_max_chars=settings.description_max_chars
            )
        else:
            clear_layer(conn, Layer.CURATED)
        deduped = run_dedup(conn, settings.dedup)
        enriched = enrich_pending(conn, settings.salary, uk_sources)
    return ProcessResult(
        from_layer,
        normalised.normalised if normalised else 0,
        deduped.jobs,
        deduped.merged,
        enriched,
    )
