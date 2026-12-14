"""FR-14, NFR-1, T-65, AC-14: live runs need --live, a printed estimate, approval and caps."""

import tomllib
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from odyssean.cli.live_options import ApprovalOption, LiveOption, exit_on_live_refusal
from odyssean.config.settings import LLMSettings
from odyssean.llm.accounting import BudgetedLLM
from odyssean.llm.live_guard import (
    ApprovalTooLowError,
    LiveNotRequestedError,
    PriceUnsetError,
    estimate_live_run,
    start_live_run,
)
from odyssean.llm.protocol import LLMResponse

PRICED = LLMSettings(input_usd_per_mtok=1.0, output_usd_per_mtok=4.0)
UNPRICED = LLMSettings()
# 10 calls x (1000 in x $1/Mtok + 500 out x $4/Mtok) = 10 x $0.003 = $0.03
EXPECTED_USD = 0.03


class _Spender:
    name = "fake"
    enabled = True

    def __init__(self, cost: float, tokens: int = 0) -> None:
        self.calls = 0
        self._cost = cost
        self._tokens = tokens

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(
            text="x", input_tokens=self._tokens, output_tokens=0, cost_usd=self._cost
        )


def _start(
    settings: LLMSettings, client: _Spender, **kwargs: object
) -> tuple[BudgetedLLM, list[str]]:
    lines: list[str] = []
    args: dict[str, object] = {
        "live": True,
        "calls": 10,
        "input_tokens_per_call": 1000,
        "output_tokens_per_call": 500,
        "approval_usd": 0.03,
    }
    args.update(kwargs)
    llm = start_live_run(client, settings, echo=lines.append, **args)  # type: ignore[arg-type]
    return llm, lines


def test_estimate_arithmetic() -> None:
    estimate = estimate_live_run(
        PRICED, calls=10, input_tokens_per_call=1000, output_tokens_per_call=500
    )
    assert estimate.total_usd == pytest.approx(EXPECTED_USD)
    assert "10 calls" in estimate.describe()
    assert "$0.0300" in estimate.describe()


async def test_estimate_approval_price_and_cap() -> None:
    """AC-14: unset price and low approval refuse before any call; correct approval prints first."""
    client = _Spender(cost=0.004)

    with pytest.raises(PriceUnsetError):
        _start(UNPRICED, client)
    with pytest.raises(ApprovalTooLowError):
        _start(PRICED, client, approval_usd=0.01)
    with pytest.raises(ApprovalTooLowError):
        _start(PRICED, client, approval_usd=None)
    with pytest.raises(LiveNotRequestedError):
        _start(PRICED, client, live=False)
    assert client.calls == 0

    llm, lines = _start(PRICED, client)
    assert lines  # estimate printed before any call
    assert "$0.0300" in lines[0]
    assert client.calls == 0
    for _ in range(10):
        await llm.try_complete("p", max_output_tokens=500)
    report = llm.report()
    assert report.cost_usd <= 0.03 + 1e-12  # spend never exceeds the approved cap
    assert report.cap_hit is True
    assert client.calls == 7  # 7 x 0.004 = 0.028; an 8th could reach 0.032 > 0.03


async def test_call_cap_and_token_cap() -> None:
    """NFR-1: the budget carries the estimated call count and total token cap."""
    calls_client = _Spender(cost=0.0, tokens=1)
    llm, _ = _start(PRICED, calls_client, calls=3, approval_usd=1.0)
    results = [await llm.try_complete("p") for _ in range(5)]
    assert calls_client.calls == 3
    assert results[3] is None
    assert llm.report().cap_reason == "max_calls"

    token_client = _Spender(cost=0.0, tokens=2000)  # cap = 10 calls x 1500 tokens = 15000
    llm, _ = _start(PRICED, token_client, approval_usd=1.0)
    for _ in range(10):
        await llm.try_complete("p")
    assert token_client.calls == 8  # 7 x 2000 < 15000 <= 8 x 2000
    assert llm.report().cap_reason == "max_tokens"


def test_marker_live_registered_and_excluded_by_default() -> None:
    config = tomllib.loads(
        (Path(__file__).resolve().parents[3] / "pyproject.toml").read_text(encoding="utf-8")
    )
    ini = config["tool"]["pytest"]["ini_options"]
    assert any(m.startswith("live") for m in ini["markers"])
    addopts: str = ini["addopts"]
    for excluded in ("not slow", "not perf", "not docker", "not live"):
        assert excluded in addopts


def test_cli_options_refuse_with_policy_exit_and_print_estimate_first() -> None:
    app = typer.Typer()

    @app.command()
    def run(live: LiveOption = False, approve_usd: ApprovalOption = None) -> None:
        lines: list[str] = []
        with exit_on_live_refusal():
            start_live_run(
                _Spender(0.0),
                PRICED,
                live=live,
                calls=10,
                input_tokens_per_call=1000,
                output_tokens_per_call=500,
                approval_usd=approve_usd,
                echo=typer.echo,
            )
        typer.echo(f"started {lines}")

    runner = CliRunner()
    assert runner.invoke(app, []).exit_code == 3
    low = runner.invoke(app, ["--live", "--approve-usd", "0.01"])
    assert low.exit_code == 3
    assert "$0.0300" in low.output
    ok = runner.invoke(app, ["--live", "--approve-usd", "0.03"])
    assert ok.exit_code == 0
    assert ok.output.index("$0.0300") < ok.output.index("started")
