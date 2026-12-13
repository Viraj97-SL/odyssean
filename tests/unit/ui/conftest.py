"""Fixtures for the UI page tests: an app on a throwaway data directory, a synthetic CV."""

from collections.abc import Iterator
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
