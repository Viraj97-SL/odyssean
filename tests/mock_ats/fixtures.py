"""Pytest fixtures for the mock ATS (registered via ``pytest_plugins`` in tests/conftest.py)."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from mock_ats.server import MockAtsServer

_FIELDS = [
    {
        "name": "name",
        "label": "Name",
        "control": "text",
        "required": True,
        "expected": {"kind": "profile", "key": "full_name"},
    },
    {
        "name": "resume",
        "label": "Resume",
        "control": "file",
        "required": True,
        "expected": {"kind": "file", "role": "cv"},
    },
]
_FORMS: dict[str, dict[str, object]] = {
    "f1": {"fields": _FIELDS},
    "f403": {"scenario": "http_403", "fields": []},
    "fredir": {"scenario": "offlist_redirect", "fields": []},
}


def write_demo_fixtures(root: Path) -> Path:
    """Write a tiny fixture tree (group ``demo``) so server tests do not depend on the packs."""
    group = root / "demo"
    group.mkdir(parents=True)
    for form_id, extra in _FORMS.items():
        truth = {"ats": "demo", "form_id": form_id, "title": form_id, **extra}
        (group / f"{form_id}.truth.json").write_text(json.dumps(truth), encoding="utf-8")
        (group / f"{form_id}.html").write_text(
            f'<form method="post" action="submit"><input name="name"><p>{form_id}</p></form>',
            encoding="utf-8",
        )
    return root


@pytest.fixture
def mock_ats(tmp_path: Path) -> Iterator[MockAtsServer]:
    """A running localhost mock ATS over a tiny demo fixture tree, stopped after the test."""
    with MockAtsServer(write_demo_fixtures(tmp_path)) as server:
        yield server


@pytest.fixture
def mock_ats_packs() -> Iterator[MockAtsServer]:
    """A running localhost mock ATS over the committed form packs."""
    with MockAtsServer() as server:
        yield server
