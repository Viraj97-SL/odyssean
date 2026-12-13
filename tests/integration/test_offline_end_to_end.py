"""FR-11 (AC-11), C71: add a CV, match and explain with sockets blocked and no API keys.

Socket blocking is total (not only the default non-local block), so any outbound or loopback
connection raises. The `ml` extra is simulated as absent, so the run must finish `degraded`
rather than fail.
"""

import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from cvgen.generate import write_persona
from sqlalchemy import insert
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.settings import load_settings
from odyssean.domain.job import Skill
from odyssean.metrics.personas import PERSONAS
from odyssean.services.cv import show_profile
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job, job_enrichment, metadata

runner = CliRunner()
NOW = datetime(2026, 12, 13, tzinfo=UTC)
KEY_VARIABLES = (
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "ODYSSEAN_LLM_PROVIDER",
)


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, socket_disabled: None) -> Path:
    """A throwaway data directory, no keys, no sockets and no `bm25s` (the `ml` extra)."""
    for name in KEY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    monkeypatch.setitem(sys.modules, "bm25s", None)  # import raises: the extra is absent
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _seed(skills: list[Skill]) -> None:
    engine = create_db_engine(load_settings())
    metadata.create_all(engine)
    clean: dict[str, Any] = {
        "job_id": "j1", "source": "fake", "source_job_id": "j1",
        "source_url": "https://example.org/j1", "title": "ML Engineer", "company_name": "Acme",
        "company_norm": "acme", "location_raw": "London", "city": "London",
        "employment_type": "full_time", "truncated": False, "description_hash": "h1",
        "description_text": "We use " + ", ".join(s.label for s in skills) + ".",
        "first_seen_at": NOW, "last_seen_at": NOW, "closed_at": None, "dedup_cluster_id": "j1",
        "is_canonical": True, "pii_stripped": True, "schema_version": 1,
    }  # fmt: skip
    enrich: dict[str, Any] = {
        "job_id": "j1", "role_family": "ml_engineer", "seniority": "mid",
        "work_model": "hybrid", "salary_source": "structured",
        "salary_annual_gbp_min": Decimal(60000), "salary_annual_gbp_max": Decimal(70000),
        "skills": [s.model_dump(mode="json") for s in skills], "is_agency": False,
        "enrichment_version": "rules-1", "provenance": {},
    }  # fmt: skip
    with engine.begin() as conn:
        conn.execute(insert(job).values(**clean))
        conn.execute(insert(job_enrichment).values(**enrich))
    engine.dispose()


def test_offline_add_match_explain_completes_degraded(offline: Path) -> None:
    """AC-11: no keys, no sockets, no `ml` extra: the run completes `degraded`, not failed."""
    cv = write_persona(PERSONAS[0], offline / "persona").pdf
    added = runner.invoke(app, ["cv", "add", str(cv)])
    assert added.exit_code == 0, added.output
    _, profile = show_profile(load_settings())
    _seed([s.skill for s in profile.skills[:3]])

    ran = runner.invoke(app, ["match", "run"])
    assert ran.exit_code == 0, ran.output
    assert ": degraded," in ran.output
    assert "j1" in ran.output

    explained = runner.invoke(app, ["match", "explain", "j1"])
    assert explained.exit_code == 0, explained.output
    assert "Matched skills:" in explained.output
