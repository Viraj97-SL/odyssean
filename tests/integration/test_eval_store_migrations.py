"""FR-15, NFR-3: the eval store has its own forward-only Alembic environment and chain."""

import shutil
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from odyssean.config.settings import Settings
from odyssean.storage import cv_tables, tables
from odyssean.storage.cv_store import is_owner_only
from odyssean.storage.eval_store import (
    ensure_eval_store,
    eval_store_path,
    migrate_eval_store,
)
from odyssean.storage.eval_tables import eval_metadata
from odyssean.storage.migrate import (
    CV_MIGRATIONS_DIR,
    EVAL_MIGRATIONS_DIR,
    MIGRATIONS_DIR,
    current_revision,
    head_revision,
)

EVAL_TABLES = {"eval_run", "eval_result", "llm_call", "agent_run", "proposal"}


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def _snapshots(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "data" / "eval" / "backups").glob("*.db"))


def test_empty_db_rerun_noop_and_drift(tmp_path: Path) -> None:
    """FR-15: empty store migrates to head, rerun is a no-op, schema matches the definitions."""
    settings = _settings(tmp_path)
    engine = ensure_eval_store(settings)
    first = migrate_eval_store(engine, settings)
    assert first.previous is None
    assert first.current == head_revision(EVAL_MIGRATIONS_DIR)
    assert set(inspect(engine).get_table_names()) >= EVAL_TABLES
    second = migrate_eval_store(engine, settings)
    assert second.previous == second.current == current_revision(engine)
    assert second.snapshot is None
    assert _snapshots(tmp_path) == []
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), eval_metadata) == []
    engine.dispose()


def test_store_is_owner_only_and_apart_from_other_chains(tmp_path: Path) -> None:
    """NFR-3: owner-only file under data_dir/eval; tables never in the jobs or CV metadata."""
    settings = _settings(tmp_path)
    engine = ensure_eval_store(settings)
    path = eval_store_path(settings)
    assert path.parent == (tmp_path / "data" / "eval").resolve()
    assert is_owner_only(path)
    assert is_owner_only(path.parent)
    assert not EVAL_TABLES & (set(tables.metadata.tables) | set(cv_tables.cv_metadata.tables))
    assert set(eval_metadata.tables) == EVAL_TABLES
    assert len({MIGRATIONS_DIR, CV_MIGRATIONS_DIR, EVAL_MIGRATIONS_DIR}) == 3
    engine.dispose()


def test_backup_before_migrate(tmp_path: Path) -> None:
    """NFR-3: a pending migration on a populated eval store first copies it."""
    settings = _settings(tmp_path)
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    location = tmp_path / "migrations_eval_next"
    shutil.copytree(EVAL_MIGRATIONS_DIR, location, ignore=shutil.ignore_patterns("__pycache__"))
    head = head_revision(EVAL_MIGRATIONS_DIR)
    (location / "versions" / "9999_next.py").write_text(
        "from alembic import op\nimport sqlalchemy as sa\n"
        f"revision = '9999'\ndown_revision = '{head}'\nbranch_labels = None\ndepends_on = None\n"
        "def upgrade() -> None:\n"
        "    op.create_table('probe', sa.Column('x', sa.Integer(), nullable=False))\n"
        "def downgrade() -> None:\n    pass\n",
        encoding="utf-8",
    )
    result = migrate_eval_store(engine, settings, script_location=location)
    assert result.current == "9999"
    assert result.snapshot is not None
    assert result.snapshot.is_file()
    assert _snapshots(tmp_path) == [result.snapshot]
    engine.dispose()
