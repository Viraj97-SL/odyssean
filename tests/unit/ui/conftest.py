"""Fixtures for the UI page tests: an app on a throwaway data directory, a synthetic CV."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cvgen.generate import write_persona
from fastapi.testclient import TestClient

from odyssean.config.settings import Settings, UISettings
from odyssean.metrics.personas import PERSONAS
from odyssean.ui.app import create_app

BASE = "http://127.0.0.1:8765"


@pytest.fixture(scope="session")
def cv_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_persona(PERSONAS[0], tmp_path_factory.mktemp("persona")).pdf


@pytest.fixture
def ui_settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data")


@pytest.fixture
def client(ui_settings: Settings) -> Iterator[TestClient]:
    app = create_app(UISettings(), app_settings=ui_settings)
    with TestClient(app, base_url=BASE) as test_client:
        yield test_client


@pytest.fixture
def matched_client(ui_settings: Settings, cv_pdf: Path) -> Iterator[tuple[TestClient, Settings]]:
    """A client on a store with a synthetic CV, two seeded postings and one finished match run."""
    from match_seed import seed_jobs
    from odyssean.services.cv import add_cv_file, show_profile
    from odyssean.services.match import run_matching

    add_cv_file(ui_settings, cv_pdf)
    _, profile = show_profile(ui_settings)
    seed_jobs(ui_settings, [s.skill for s in profile.skills[:3]], seen_at=datetime.now(UTC))
    run_matching(ui_settings)
    app = create_app(UISettings(), app_settings=ui_settings)
    with TestClient(app, base_url=BASE) as test_client:
        yield test_client, ui_settings
