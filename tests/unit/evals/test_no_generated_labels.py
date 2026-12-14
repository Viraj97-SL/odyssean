"""SPEC-005 FR-4, FR-5 (AC-4, AC-5), T-58: the service never defaults, guesses or pre-fills."""

from pathlib import Path

import pytest
from label_env import MakeEnv
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.evals.labels import LabelRejectedError
from odyssean.evals.service import read_records, save_label, show_item, status


def test_no_default_save_without_choice_422(make_env: MakeEnv) -> None:
    """FR-5: a save without an explicit choice is rejected; unsure and skip are recorded."""
    env = make_env(count=4)
    base = (env.data_dir, env.set_name)
    for empty in (None, {}, {"role_family": "other"}, {"seniority": "mid"}):
        with pytest.raises(LabelRejectedError):
            save_label(*base, "item-0", empty, rubric=env.rubric)
    assert read_records(*base) == []

    unsure = save_label(
        *base, "item-0", {"role_family": "unsure", "seniority": "unsure"}, rubric=env.rubric
    )
    assert unsure.labels == {"role_family": "unsure", "seniority": "unsure"}
    skipped = save_label(*base, "item-1", None, skip=True, rubric=env.rubric)
    assert (skipped.decision.value, skipped.labels) == ("skip", {})
    with pytest.raises(LabelRejectedError):
        save_label(*base, "item-2", {"role_family": "other", "seniority": "mid"},
                   skip=True, rubric=env.rubric)  # fmt: skip
    with pytest.raises(LabelRejectedError):
        save_label(*base, "item-0", {"role_family": "other", "seniority": "mid"}, rubric=env.rubric)

    got = status(*base)
    assert (got.total, got.labelled, got.skipped, got.remaining) == (4, 1, 1, 2)


def test_view_shows_text_and_choices_only(make_env: MakeEnv) -> None:
    """FR-4: an item view holds the text and the allowed values, with no default among them."""
    env = make_env(count=2)
    view = show_item(env.data_dir, env.set_name)
    assert view is not None
    assert view.item_id == "item-0"
    assert view.parts[0].text == "Synthetic posting number 0-0."
    assert (view.position, view.total) == (1, 2)
    assert set(view.choices) == {"role_family", "seniority"}
    assert not hasattr(view, "default")
    save_label(env.data_dir, env.set_name, "item-0",
               {"role_family": "other", "seniority": "mid"}, rubric=env.rubric)  # fmt: skip
    again = show_item(env.data_dir, env.set_name)
    assert again is not None
    assert again.item_id == "item-1"  # the earlier label is not shown or offered for edit
    assert show_item(env.data_dir, env.set_name) == again  # the same until it is labelled


def test_repeats_are_shown_blind_and_later(make_env: MakeEnv) -> None:
    """FR-7: a re-presentation looks like any item and comes after the primary items."""
    env = make_env(count=3, repeats=("item-0",))
    for item in ("item-0", "item-1", "item-2"):
        view = show_item(env.data_dir, env.set_name)
        assert view is not None
        assert view.item_id == item
        save_label(env.data_dir, env.set_name, item,
                   {"role_family": "other", "seniority": "mid"}, rubric=env.rubric)  # fmt: skip
    view = show_item(env.data_dir, env.set_name)
    assert view is not None
    assert view.item_id == "item-0"
    second = {"role_family": "other", "seniority": "senior"}
    again = save_label(env.data_dir, env.set_name, "item-0", second, rubric=env.rubric)
    assert again.repeat is True
    assert show_item(env.data_dir, env.set_name) is None
    assert status(env.data_dir, env.set_name).repeats_done == 1


def test_unavailable_text_can_only_be_skipped(make_env: MakeEnv) -> None:
    """FR-3: with the cached text gone the item cannot be labelled, only skipped."""
    env = make_env(count=1)
    (env.data_dir / "eval" / env.set_name / "postings.jsonl").unlink()
    with pytest.raises(LabelRejectedError):
        save_label(env.data_dir, env.set_name, "item-0",
                   {"role_family": "other", "seniority": "mid"}, rubric=env.rubric)  # fmt: skip
    assert save_label(env.data_dir, env.set_name, "item-0", None, skip=True, rubric=env.rubric)


# -- CLI --------------------------------------------------------------------------------------

runner = CliRunner()


def test_cli_show_set_status(make_env: MakeEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-4: `eval label show|set|status` call the service; a save needs an explicit choice."""
    env = make_env(count=2)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(env.data_dir))
    rubric = ["--rubric", str(env.rubric)]
    shown = runner.invoke(app, ["eval", "label", "show", "postings"])
    assert shown.exit_code == 0, shown.output
    assert "Synthetic posting number 0-0." in shown.output
    assert "none is pre-selected" in shown.output

    empty = runner.invoke(app, ["eval", "label", "set", "postings", "item-0", *rubric])
    assert empty.exit_code == 2
    assert "choose a value" in empty.output
    half = runner.invoke(
        app, ["eval", "label", "set", "postings", "item-0", "--role-family", "other", *rubric]
    )
    assert half.exit_code == 2

    done = runner.invoke(
        app,
        ["eval", "label", "set", "postings", "item-0", "--role-family", "unsure",
         "--seniority", "mid", "--salary-not-stated", *rubric],
    )  # fmt: skip
    assert done.exit_code == 0, done.output
    skipped = runner.invoke(app, ["eval", "label", "set", "postings", "item-1", "--skip", *rubric])
    assert skipped.exit_code == 0, skipped.output
    got = runner.invoke(app, ["eval", "label", "status", "postings"])
    assert "1 labelled, 1 skipped, 0 left of 2" in got.output
    nothing = runner.invoke(app, ["eval", "label", "show", "postings"])
    assert "nothing left" in nothing.output


def test_cli_refuses_without_rubric(make_env: MakeEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-8: the CLI save is refused while the rubric is not approved."""
    env = make_env(count=1, approved=False)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(env.data_dir))
    args = ["eval", "label", "set", "postings", "item-0", "--role-family", "other",
            "--seniority", "mid", "--rubric", str(env.rubric)]  # fmt: skip
    result = runner.invoke(app, args)
    assert result.exit_code == 2
    assert "approved" in result.output
    assert not Path(env.data_dir / "eval" / "postings" / "labels.local.jsonl").exists()
