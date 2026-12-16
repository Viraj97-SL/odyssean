"""SPEC-005 FR-7 (AC-7): `eval freeze` splits, measures self-consistency and refuses gaps;
`eval verify` recomputes hashes and reports drifted or purged text as unavailable."""

from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from label_env import LabelEnv, MakeEnv, digest
from odyssean.evals.freeze import FreezeRefusedError, freeze, verify
from odyssean.evals.human_set import check_human_set, read_manifest
from odyssean.evals.labels import Decision, LabelRecord
from odyssean.evals.sample_file import read_sample
from odyssean.evals.service import LABELS_LOCAL

FAMILIES = ("ml_engineer", "data_scientist", "analyst", "other")
TODAY = date(2026, 12, 14)


def _write_records(env: LabelEnv, *, repeat_flip: int = 0, skip_last: int = 0) -> None:
    """Synthetic labels: item i gets family i % 4; repeats agree except `repeat_flip` of them."""
    sample = read_sample(env.data_dir, env.set_name)
    lines: list[str] = []

    def record(index: int, item_id: str, family: str, *, repeat: bool, skip: bool) -> str:
        item = next(i for i in sample.items if i.item_id == item_id)
        return LabelRecord(
            item_id=item_id,
            set_name="postings",
            job_ids=item.job_ids,
            description_hashes=item.description_hashes,
            rubric_version="rubric-test",
            decision=Decision.SKIP if skip else Decision.LABELLED,
            labels={} if skip else {"role_family": family, "seniority": "mid"},
            repeat=repeat,
        ).model_dump_json()

    count = len(sample.items)
    for index, item in enumerate(sample.items):
        skipped = index >= count - skip_last
        lines.append(record(index, item.item_id, FAMILIES[index % 4], repeat=False, skip=skipped))
    for number, item_id in enumerate(sample.repeats):
        index = int(item_id.split("-")[1])
        family = FAMILIES[(index + 1) % 4] if number < repeat_flip else FAMILIES[index % 4]
        lines.append(record(index, item_id, family, repeat=True, skip=False))
    path = env.data_dir / "eval" / env.set_name / LABELS_LOCAL
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _env(make_env: MakeEnv, count: int = 200, repeats: int = 20) -> LabelEnv:
    return make_env(
        count=count, repeats=tuple(f"item-{i * (count // repeats)}" for i in range(repeats))
    )


def test_split_repeats_kappa_and_unavailable(make_env: MakeEnv, tmp_path: Path) -> None:
    """AC-7: stratified reproducible split, kappa and PABAK, unlabelled blocks, unavailable."""
    env = _env(make_env)
    evals = tmp_path / "docs" / "evals"
    _write_records(env, repeat_flip=2)

    manifest = freeze(env.data_dir, env.set_name, evals, today=TODAY)
    root = evals / "human" / "postings"
    assert check_human_set(root) == []
    assert manifest.counts["items"] == 200
    assert manifest.counts["dev"] + manifest.counts["held_out"] == 200
    assert manifest.counts["held_out"] == 100  # every stratum has 50 items: half each
    assert manifest.intra_rater is not None
    assert manifest.intra_rater.repeats == 20
    assert manifest.intra_rater.kappa is not None
    assert 0.5 < manifest.intra_rater.kappa < 1.0  # 18 of 20 repeats agree
    assert manifest.intra_rater.pabak is not None
    assert manifest.intra_rater.pabak == pytest.approx((9 * 0.9 - 1) / 8)  # nine allowed values
    assert manifest.rubric_version == "rubric-test"
    assert manifest.corpus_id == "c" * 64
    assert read_manifest(root).label_quality == "human"

    clean = verify(env.data_dir, evals, "postings")
    assert clean.problems == []
    assert clean.unavailable == []

    (env.data_dir / "eval" / "postings" / "postings.jsonl").unlink()
    gone = verify(env.data_dir, evals, "postings")
    assert gone.problems == []  # not wrong: unavailable
    assert len(gone.unavailable) == 200


def test_split_is_stratified_and_reproducible(make_env: MakeEnv, tmp_path: Path) -> None:
    """FR-7: each label value is split by the seed; the same inputs give the same files."""
    first = tmp_path / "a" / "docs" / "evals"
    second = tmp_path / "b" / "docs" / "evals"
    env = _env(make_env, count=60, repeats=6)
    _write_records(env)
    one = freeze(env.data_dir, env.set_name, first, today=TODAY)
    two = freeze(env.data_dir, env.set_name, second, today=TODAY)
    assert one.files == two.files
    lines = (
        (first / "human" / "postings" / one.labels_file).read_text(encoding="utf-8").splitlines()
    )
    split_by_family: Counter[tuple[bool, str]] = Counter()
    for line in lines:
        split_by_family[
            ("held_out" in line, FAMILIES[int(line.split("item-")[1].split('"')[0]) % 4])
        ] += 1
    assert all(split_by_family[(True, f)] in (7, 8) for f in FAMILIES)


def test_unlabelled_item_blocks_freeze(make_env: MakeEnv, tmp_path: Path) -> None:
    """FR-7: an item with no decision, or a repeat not yet shown, refuses the freeze."""
    env = _env(make_env, count=20, repeats=2)
    _write_records(env)
    path = env.data_dir / "eval" / env.set_name / LABELS_LOCAL
    kept = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(kept[1:]) + "\n", encoding="utf-8")  # item-0 has no record
    with pytest.raises(FreezeRefusedError, match="unlabelled"):
        freeze(env.data_dir, env.set_name, tmp_path / "docs" / "evals", today=TODAY)
    path.write_text("\n".join(kept[:-2]) + "\n", encoding="utf-8")  # the repeats are missing
    with pytest.raises(FreezeRefusedError, match="repeat"):
        freeze(env.data_dir, env.set_name, tmp_path / "docs" / "evals", today=TODAY)


def test_skipped_items_are_counted_not_frozen(make_env: MakeEnv, tmp_path: Path) -> None:
    """FR-7: a skipped item is a decision; it is counted in the manifest, not in the labels."""
    env = _env(make_env, count=20, repeats=2)
    _write_records(env, skip_last=3)
    manifest = freeze(env.data_dir, env.set_name, tmp_path / "docs" / "evals", today=TODAY)
    assert manifest.counts["items"] == 17
    assert manifest.counts["skipped"] == 3


def test_verify_reports_drift_not_error(make_env: MakeEnv, tmp_path: Path) -> None:
    """FR-7: drifted text is `unavailable`; a changed label file is a problem."""
    env = _env(make_env, count=20, repeats=2)
    evals = tmp_path / "docs" / "evals"
    _write_records(env)
    manifest = freeze(env.data_dir, env.set_name, evals, today=TODAY)
    cache_path = env.data_dir / "eval" / "postings" / "postings.jsonl"
    cache_path.write_text(
        cache_path.read_text(encoding="utf-8").replace("number 0-0", "number 9-9"), encoding="utf-8"
    )
    report = verify(env.data_dir, evals, "postings")
    assert report.problems == []
    assert report.unavailable == ["item-0"]  # tampered text is refused, never shown or scored
    labels = evals / "human" / "postings" / manifest.labels_file
    labels.write_text(labels.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert any("sha256" in p for p in verify(env.data_dir, evals, "postings").problems)
    assert digest("x")


def test_cli_freeze_and_verify(
    make_env: MakeEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-7: the CLI freezes, then verifies; a tampered file fails verify with exit 1."""
    from typer.testing import CliRunner

    from odyssean.cli import app

    env = _env(make_env, count=20, repeats=2)
    _write_records(env)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(env.data_dir))
    evals = str(tmp_path / "docs" / "evals")
    runner = CliRunner()
    done = runner.invoke(app, ["eval", "freeze", "postings", "--evals-root", evals])
    assert done.exit_code == 0, done.output
    assert "intra-rater" in done.output
    ok = runner.invoke(app, ["eval", "verify", "postings", "--evals-root", evals])
    assert ok.exit_code == 0, ok.output
    assert "hashes match" in ok.output
    labels = tmp_path / "docs" / "evals" / "human" / "postings" / "labels.v1.jsonl"
    labels.write_text("{}\n", encoding="utf-8")
    bad = runner.invoke(app, ["eval", "verify", "postings", "--evals-root", evals])
    assert bad.exit_code == 1


def test_cli_verify_all_skips_sets_not_frozen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-7: `eval verify` with no set name says which sets are not frozen yet and exits 0."""
    from typer.testing import CliRunner

    from odyssean.cli import app

    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    result = CliRunner().invoke(app, ["eval", "verify", "--evals-root", str(tmp_path / "docs")])
    assert result.exit_code == 0, result.output
    assert result.output.count("not frozen yet") == 3
