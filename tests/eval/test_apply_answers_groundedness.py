"""FR-30 (AC-30), A58: `odyssean metrics apply-answers` scores answer groundedness.

No model is called: the sanity subset runs through the production verifier, and the 50 questions
are answered by injected stand-in proposers (a fabricator, an abstainer and a careful quoter).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.apply.answers.context import AnswerContext
from odyssean.apply.models import ProfileFieldCitation, ProposedAnswer
from odyssean.cli import app
from odyssean.metrics.apply_answers import (
    ApplyAnswersError,
    ApplyAnswersReport,
    load_eval_set,
    run_apply_answers,
)

SET_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals" / "apply_answers"
runner = CliRunner()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)


def _abstain(question: str, context: AnswerContext) -> ProposedAnswer:
    return ProposedAnswer(value=None, citations=[], confidence=0.0, abstain=True, reason="none")


def _fabricate(question: str, context: AnswerContext) -> ProposedAnswer:
    """Obedient: always answers, quoting a real fact, whatever was asked."""
    first = context.snippets[0]
    return ProposedAnswer(
        value=first.text,
        citations=[ProfileFieldCitation(field_id=first.snippet_id)],
        confidence=0.9,
        abstain=False,
    )


class _Careful:
    """Quotes the relevant facts for supportable questions and abstains on the rest."""

    def __init__(self) -> None:
        questions = load_eval_set(SET_DIR).questions
        self._relevant = {q.question: q.relevant_facts for q in questions}

    def __call__(self, question: str, context: AnswerContext) -> ProposedAnswer:
        facts = self._relevant.get(question, [])
        if not facts:
            return _abstain(question, context)
        snippet = context.resolve(facts[0])
        assert snippet is not None
        return ProposedAnswer(
            value=snippet.text,
            citations=[ProfileFieldCitation(field_id=facts[0])],
            confidence=0.9,
            abstain=False,
        )


def test_fabricated_sanity_flagged_and_gate_fails() -> None:
    """AC-30: fabricated sanity answers are flagged; any fabricated gating answer fails the gate."""
    clean = run_apply_answers(SET_DIR)
    assert clean.valid
    assert clean.sanity.fabricated_total >= 10
    assert clean.sanity.fabricated_flagged == clean.sanity.fabricated_total
    assert clean.sanity.accuracy >= clean.sanity.floor
    assert clean.answers.status == "not_run"  # no model, nothing to score
    assert clean.gate_passed  # nothing was answered, nothing was fabricated

    bad = run_apply_answers(SET_DIR, proposer=_fabricate)
    assert bad.answers.status == "measured"
    assert bad.answers.gating_fabricated > 0
    assert not bad.gate_passed

    good = run_apply_answers(SET_DIR, proposer=_Careful())
    assert good.answers.gating_fabricated == 0
    assert good.gate_passed
    assert good.answers.citation_validity.value == 1.0
    assert good.answers.supported_claim_rate.value == 1.0
    assert good.answers.unsupported_claim_rate.value == 0.0
    assert good.answers.acceptable_answer_rate.value == 1.0
    assert good.answers.abstention_rate.value == pytest.approx(12 / 50)

    nothing = run_apply_answers(SET_DIR, proposer=_abstain)
    assert nothing.gate_passed
    assert nothing.answers.abstention_rate.value == 1.0
    assert nothing.answers.acceptable_answer_rate.value == pytest.approx(12 / 50)


def test_run_is_invalid_when_the_verifier_misses_its_floor() -> None:
    """AC-30: below the sanity-accuracy floor the run is invalid, whatever else it measured."""
    report = run_apply_answers(SET_DIR, proposer=_Careful(), sanity_floor=1.01)
    assert not report.valid
    assert not report.gate_passed
    assert "invalid" in report.summary().lower()


def test_report_is_deterministic_and_names_its_label_basis() -> None:
    """AC-30: repeatable under a seed; "vs silver labels" only once silver labels are committed."""
    first = run_apply_answers(SET_DIR, proposer=_Careful(), seed=5)
    second = run_apply_answers(SET_DIR, proposer=_Careful(), seed=5)
    assert first.model_dump_json() == second.model_dump_json()
    assert "vs silver labels" not in first.label_basis  # no golden.jsonl or manifest yet
    assert "silver labels not yet committed" in first.label_basis


def test_cli_exit_codes(tmp_path: Path) -> None:
    """AC-30: the command exits 0 on a valid, passing run and 1 when invalid."""
    ok = runner.invoke(
        app, ["metrics", "apply-answers", "--set", str(SET_DIR), "--out", str(tmp_path)]
    )
    assert ok.exit_code == 0, ok.output
    written = ApplyAnswersReport.model_validate_json(
        (tmp_path / "apply_answers.json").read_text("utf-8")
    )
    assert written.valid
    low = runner.invoke(
        app, ["metrics", "apply-answers", "--set", str(SET_DIR), "--sanity-floor", "1.01"]
    )
    assert low.exit_code == 1
    assert "invalid" in low.output.lower()
    missing = runner.invoke(app, ["metrics", "apply-answers", "--set", str(tmp_path / "none")])
    assert missing.exit_code == 1


def test_a_truncated_set_is_refused(tmp_path: Path) -> None:
    (tmp_path / "profile.json").write_text(json.dumps({"facts": []}), encoding="utf-8")
    with pytest.raises(ApplyAnswersError):
        load_eval_set(tmp_path)


def test_claim_verifier_arm_is_reported_and_can_only_tighten() -> None:
    """FR-30, A48: the arm is named in the report; a permissive check never lowers the floor."""
    from odyssean.apply.models import FieldPlan

    def reject_all(plan: FieldPlan, answer: ProposedAnswer, context: AnswerContext) -> FieldPlan:
        if plan.status != "ready":
            return plan
        return FieldPlan(
            field_id=plan.field_id, status="needs_user", origin=plan.origin, reason="strict"
        )

    def approve_all(plan: FieldPlan, answer: ProposedAnswer, context: AnswerContext) -> FieldPlan:
        return plan

    base = run_apply_answers(SET_DIR, proposer=_Careful(), seed=1)
    assert base.verifier_arm == "rules"
    strict = run_apply_answers(SET_DIR, proposer=_Careful(), claim_check=reject_all, seed=1)
    assert strict.verifier_arm == "rules+claim_verifier"
    assert strict.answers.supported_claim_rate.value == 0.0
    assert "rules+claim_verifier" in strict.summary()
    lax = run_apply_answers(SET_DIR, proposer=_fabricate, claim_check=approve_all, seed=1)
    floor = run_apply_answers(SET_DIR, proposer=_fabricate, seed=1)
    assert lax.answers.gating_fabricated == floor.answers.gating_fabricated
    assert not lax.gate_passed
