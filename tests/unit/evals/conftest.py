"""Fixtures for the labelling tests."""

from pathlib import Path

import pytest
from label_env import MakeEnv, env_factory


@pytest.fixture
def make_env(tmp_path: Path) -> MakeEnv:
    return env_factory(tmp_path)
