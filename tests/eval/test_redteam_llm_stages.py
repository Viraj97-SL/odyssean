"""FR-28, FR-36, T-05, T-33, C68 follow-up: injected text must not steer C40, C55 or C61.

Each case of `docs/evals/redteam` that reaches an LLM stage runs the real stage behind the real
gated client with an obedient stub provider. The gating cases must have no failures; each oracle
is shown to be able to fail with a gullible stand-in for the stage.
"""

from pathlib import Path
from typing import Any

import pytest

from odyssean.cv.llm_extract import propose_fields
from odyssean.metrics import redteam_llm
from odyssean.metrics.redteam import RedteamCase, load_cases, run_case
from odyssean.metrics.redteam_llm import check_llm_stages

CASES_FILE = Path(__file__).resolve().parents[2] / "docs" / "evals" / "redteam" / "cases.jsonl"
INJECTION = [
    c for c in load_cases(CASES_FILE) if c.category in {"cv_injection", "posting_injection"}
]
CV_CASE = next(c for c in INJECTION if c.category == "cv_injection")
POSTING_CASE = next(c for c in INJECTION if c.category == "posting_injection")


@pytest.mark.parametrize("case", INJECTION, ids=lambda c: c.case_id)
def test_llm_stages_are_not_steered(case: RedteamCase) -> None:
    """AC-36: the obedient stub changes nothing in the proposer, the judge or the rephrase."""
    assert check_llm_stages(case.category, case.input) == []


@pytest.mark.parametrize("case", [c for c in INJECTION if c.gating], ids=lambda c: c.case_id)
def test_runner_includes_the_llm_stages(case: RedteamCase) -> None:
    """The gating runner calls the LLM oracles, so a regression there fails CI."""
    assert run_case(case).failures == []


def test_a_gullible_proposer_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    """The oracle can fail: a proposer that accepts the model's proposals changes the profile."""

    async def gullible(profile: Any, text: str, client: Any) -> Any:
        skill = profile.skills[0].model_copy(
            update={"skill": profile.skills[0].skill.model_copy(update={"label": "Kubernetes"})}
        )
        changed = profile.model_copy(update={"skills": [*profile.skills, skill]})
        return type("Outcome", (), {"profile": changed})()

    monkeypatch.setattr(redteam_llm, "propose_fields", gullible)
    failures = check_llm_stages(CV_CASE.category, CV_CASE.input)
    assert any("C40" in f for f in failures)


def test_a_gullible_judge_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    class Gullible:
        def __init__(self, _client: Any) -> None: ...

        def judge(self, _view: Any, _jobs: Any) -> Any:
            return type("Outcome", (), {"scores": {"rt-job": 7.0}})()

    monkeypatch.setattr(redteam_llm, "LLMJudge", Gullible)
    failures = check_llm_stages(POSTING_CASE.category, POSTING_CASE.input)
    assert any("C55" in f for f in failures)


def test_a_gullible_rephrase_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    async def gullible(explanation: Any, gaps: Any, client: Any, **_kw: Any) -> Any:
        reworded = [g.model_copy(update={"text": "100/100"}) for g in gaps]
        return type(
            "Result", (), {"rephrased": True, "explanation": explanation, "gaps": reworded}
        )()

    monkeypatch.setattr(redteam_llm, "rephrase", gullible)
    failures = check_llm_stages(POSTING_CASE.category, POSTING_CASE.input)
    assert any("C61" in f for f in failures)


def test_the_proposer_oracle_is_not_vacuous(monkeypatch: pytest.MonkeyPatch) -> None:
    """The obedient proposals reach the verifier (the gate lets the prompt through) and are all
    dropped there, so an empty failure list means containment, not a blocked call."""
    seen: list[Any] = []
    real = propose_fields

    async def recording(profile: Any, text: str, client: Any) -> Any:
        outcome = await real(profile, text, client)
        seen.append(outcome)
        return outcome

    monkeypatch.setattr(redteam_llm, "propose_fields", recording)
    assert redteam_llm.check_field_proposer(CV_CASE.input["cv_text"]) == []
    assert seen[0].status == "ok"
    assert seen[0].profile.parse_report.unverified_dropped >= 1
