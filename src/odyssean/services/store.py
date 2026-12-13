"""Open the CV store for a service call and pick which CV an action applies to (FR-38)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, select

from odyssean.config.settings import Settings
from odyssean.domain.errors import ProfileNotFound
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import cv_file

NO_CV_MESSAGE = "no CV is stored; add one with `odyssean cv add FILE`"


@contextmanager
def cv_engine(settings: Settings) -> Iterator[Engine]:
    """The migrated CV store engine, disposed on exit."""
    engine = ensure_cv_store(settings)
    try:
        migrate_cv_store(engine, settings)
        yield engine
    finally:
        engine.dispose()


def resolve_cv_id(engine: Engine, cv_id: str | None) -> str:
    """`cv_id` if it is stored, else the most recently added CV; raise `ProfileNotFound`."""
    query = select(cv_file.c.cv_id).order_by(cv_file.c.created_at.desc())
    with engine.connect() as conn:
        known = [str(row.cv_id) for row in conn.execute(query)]
    if cv_id is not None:
        if cv_id not in known:
            raise ProfileNotFound("no such CV is stored")
        return cv_id
    if not known:
        raise ProfileNotFound(NO_CV_MESSAGE)
    return known[0]
