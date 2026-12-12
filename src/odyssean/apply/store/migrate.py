"""Open the apply store: the CV store, created and migrated to head (forward-only, with backup)."""

from __future__ import annotations

from sqlalchemy import Engine

from odyssean.config.settings import Settings
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store


def open_apply_store(settings: Settings) -> Engine:
    """Return an engine on the owner-only CV store with every migration applied.

    Assisted apply must not assume a CV was uploaded, so it creates the store itself.
    """
    engine = ensure_cv_store(settings)
    try:
        migrate_cv_store(engine, settings)
    except Exception:
        engine.dispose()
        raise
    return engine
