"""Layer helpers: clearing a layer so it can be rebuilt from the one below (FR-28, FR-30)."""

from __future__ import annotations

from enum import StrEnum

from sqlalchemy import Connection, Table, delete

from odyssean.storage.tables import job, job_enrichment, job_skill, raw_posting, reject


class Layer(StrEnum):
    RAW = "raw"
    CLEAN = "clean"
    CURATED = "curated"


# Tables per layer, upper layers first so deletes respect foreign keys.
_LAYER_TABLES: dict[Layer, tuple[Table, ...]] = {
    Layer.CURATED: (job_skill, job_enrichment),
    Layer.CLEAN: (job,),
    Layer.RAW: (raw_posting, reject),
}
_ORDER = (Layer.CURATED, Layer.CLEAN, Layer.RAW)


def clear_layer(conn: Connection, layer: Layer) -> None:
    """Delete `layer` and every layer derived from it; reference and run tables are kept."""
    for current in _ORDER[: _ORDER.index(layer) + 1]:
        for table in _LAYER_TABLES[current]:
            conn.execute(delete(table))
