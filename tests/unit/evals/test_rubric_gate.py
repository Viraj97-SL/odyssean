"""SPEC-005 FR-8 (AC-8): no label is saved without an approved rubric version."""

from pathlib import Path

import pytest

from label_env import MakeEnv, write_rubric
from odyssean.evals.rubric import RubricNotApprovedError, approved_rubric_version
from odyssean.evals.service import read_records, save_label

CHOICE = {"role_family": "other", "seniority": "unknown"}


def test_save_refused_without_rubric(make_env: MakeEnv, tmp_path: Path) -> None:
    """FR-8: a draft rubric, a missing rubric or a rubric with no version refuses the save."""
    env = make_env(approved=False)
    with pytest.raises(RubricNotApprovedError):
        save_label(env.data_dir, env.set_name, "item-0", CHOICE, rubric=env.rubric)
    with pytest.raises(RubricNotApprovedError):
        save_label(env.data_dir, env.set_name, "item-0", CHOICE, rubric=tmp_path / "missing.md")
    nover = tmp_path / "nover.md"
    nover.write_text("Status: approved\n", encoding="utf-8")
    with pytest.raises(RubricNotApprovedError):
        approved_rubric_version(nover)
    assert read_records(env.data_dir, env.set_name) == []

    write_rubric(env.rubric, approved=True, version="rubric-v1")
    saved = save_label(env.data_dir, env.set_name, "item-0", CHOICE, rubric=env.rubric)
    assert saved.rubric_version == "rubric-v1"
