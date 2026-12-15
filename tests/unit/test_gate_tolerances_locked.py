"""FR-55, NFR-4, T-66: gate tolerances are one file whose hash is locked (L88)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from odyssean.evals.gate_lock import gates_hash, read_lock

ROOT = Path(__file__).resolve().parents[2]
GATES = ROOT / "docs" / "evals" / "gates.toml"
LOCK = ROOT / "docs" / "evals" / "gates.lock"
PROVISIONAL = {  # Decision 4: the loosest values that may ever stand; ADR-0012 may only tighten
    "ndcg_at_10": 0.02,
    "accuracy": 0.02,
    "kappa": 0.02,
    "numeric_faithfulness": 0.0,
    "name_swap": 0.0,
}


def test_hash_matches_adr() -> None:
    """AC-55: a tolerance edit without a lock update fails here (the lock moves into ADR-0012)."""
    assert gates_hash(GATES) == read_lock(LOCK), (
        "docs/evals/gates.toml changed without docs/evals/gates.lock; "
        "a gate change needs maintainer review (SPEC-005 FR-55)"
    )


def test_loosened_tolerance_changes_the_hash(tmp_path: Path) -> None:
    """NFR-4: any edit, however small, moves the hash, so loosening is always visible."""
    loosened = tmp_path / "gates.toml"
    loosened.write_text(GATES.read_text(encoding="utf-8").replace("kappa = 0.02", "kappa = 0.05"))
    assert gates_hash(loosened) != read_lock(LOCK)


def test_hash_ignores_line_endings(tmp_path: Path) -> None:
    """The hash is the same on Windows and Linux checkouts."""
    crlf = tmp_path / "gates.toml"
    crlf.write_bytes(GATES.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert gates_hash(crlf) == gates_hash(GATES)


def test_tolerances_are_no_looser_than_decision_4() -> None:
    """Decision 4: 0.02 absolute on nDCG@10, accuracy and kappa; 0 for faithfulness and swap."""
    tolerance = tomllib.loads(GATES.read_text(encoding="utf-8"))["tolerance"]
    assert set(tolerance) == set(PROVISIONAL)
    for kind, value in tolerance.items():
        assert 0.0 <= value <= PROVISIONAL[kind], kind


def test_eval_gate_refuses_a_changed_gates_file(tmp_path: Path) -> None:
    """T-66: the gate itself fails when the tolerances no longer match the lock."""
    from odyssean.evals.experiments.gate import run_gate

    baselines = tmp_path / "baselines.json"
    baselines.write_text(
        '{"version": 1, "entries": [{"runner": "r", "prompt_hashes": {}, "models": {},'
        ' "metrics": {"m": {"kind": "kappa", "baseline": 0.5}}}]}',
        encoding="utf-8",
    )
    loosened = tmp_path / "gates.toml"
    loosened.write_text("version = 1\n[tolerance]\nkappa = 0.5\n", encoding="utf-8")
    report = run_gate(baselines, loosened, {}, lock_path=LOCK)
    assert "lock" in {f.kind for f in report.findings}
    with pytest.raises(FileNotFoundError):
        read_lock(tmp_path / "nope.lock")
