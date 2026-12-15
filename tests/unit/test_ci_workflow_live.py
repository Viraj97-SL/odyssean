"""FR-57, T-65, NFR-9: live capability evals are scheduled, capped and never on pull requests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from live_eval_preflight import estimate_usd, preflight

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "live-evals.yml"
FULL_ENV = {
    "LIVE_EVAL_MONTHLY_CAP_USD": "5",
    "LIVE_EVAL_INPUT_USD_PER_MTOK": "1.0",
    "LIVE_EVAL_OUTPUT_USD_PER_MTOK": "4.0",
    "LIVE_EVAL_MAX_CALLS": "100",
    "LIVE_EVAL_INPUT_TOKENS_PER_CALL": "2000",
    "LIVE_EVAL_OUTPUT_TOKENS_PER_CALL": "500",
}


@pytest.fixture(scope="module")
def workflow() -> dict[Any, Any]:
    loaded = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_no_pr_trigger_cap_and_estimate(workflow: dict[Any, Any]) -> None:
    """AC-57: schedule and dispatch only; the estimate step comes first; secrets by name only."""
    triggers = workflow[True]  # YAML 1.1: `on` parses as True
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["live-evals"]
    assert "if" not in job or "pull_request" not in str(job["if"])
    steps = job["steps"]
    runs = [str(s.get("run", "")) for s in steps]
    first_run = next(i for i, r in enumerate(runs) if r)
    uses_checkout_first = steps[0].get("uses", "").startswith("actions/checkout@")
    assert uses_checkout_first
    preflight_at = next(i for i, r in enumerate(runs) if "live_eval_preflight" in r)
    live_at = next(i for i, r in enumerate(runs) if "-m live" in r)
    assert first_run <= preflight_at < live_at, "the estimate is printed before any live call"
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "vars.LIVE_EVAL_MONTHLY_CAP_USD" in text
    assert "secrets.LIVE_EVAL_GEMINI_API_KEY" in text
    assert text.count("secrets.") == text.count("secrets.LIVE_EVAL_GEMINI_API_KEY")
    live_step = steps[live_at]
    assert "ODYSSEAN_LLM_MAX_COST_USD_PER_RUN" in live_step["env"], "the cap reaches BudgetedLLM"
    for key in ("pull_request", "pull_request_target", "push", "fork"):
        assert key not in triggers


def test_secret_only_in_the_live_step(workflow: dict[Any, Any]) -> None:
    """T-65: the preflight step and the install step never see the key."""
    for step in workflow["jobs"]["live-evals"]["steps"]:
        has_secret = "secrets." in yaml.safe_dump(step)
        assert has_secret == ("-m live" in str(step.get("run", "")))


def test_preflight_refuses_unset_cap_price_and_over_cap(capsys: pytest.CaptureFixture[str]) -> None:
    """FR-57: it prints the estimate first, then refuses unless cap, prices and estimate agree."""
    assert estimate_usd(FULL_ENV) == pytest.approx(100 * (2000 * 1.0 + 500 * 4.0) / 1_000_000)
    assert preflight(FULL_ENV) == 0
    printed = capsys.readouterr().out
    assert printed.index("estimate") < printed.index("cap")
    for missing in FULL_ENV:
        env = {k: v for k, v in FULL_ENV.items() if k != missing}
        assert preflight(env) == 1, missing
    for key in ("LIVE_EVAL_MONTHLY_CAP_USD", "LIVE_EVAL_INPUT_USD_PER_MTOK"):
        assert preflight({**FULL_ENV, key: "0"}) == 1, key
    assert preflight({**FULL_ENV, "LIVE_EVAL_MONTHLY_CAP_USD": "not-a-number"}) == 1
    assert preflight({**FULL_ENV, "LIVE_EVAL_MONTHLY_CAP_USD": "0.1"}) == 1  # estimate 0.4 > cap
    assert "refused" in capsys.readouterr().err
