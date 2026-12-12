"""T76 / FR-35 / EXP-016: silver-set generation, assembly and the freeze gate (no network)."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from odyssean.llm.accounting import BudgetedLLM, LLMBudget
from odyssean.llm.protocol import LLMResponse
from odyssean.metrics.golden import MANIFEST_NAME, GoldenItem, GoldenManifest
from odyssean.metrics.labelling import LabelCache
from odyssean.metrics.silver_inputs import pair_inputs, silver_postings
from odyssean.metrics.silver_run import run_stage
from odyssean.metrics.silver_stages import _salary

Responder = Callable[[str], str]


def reply(label: str, confidence: float = 0.9) -> str:
    return json.dumps({"label": label, "confidence": confidence, "reason": "rubric"})


class Fake:
    enabled = True

    def __init__(self, name: str, responder: Responder) -> None:
        self.name, self._responder = name, responder

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        return LLMResponse(text=self._responder(prompt), cost_usd=0.001)


def clients(flash: Responder, gemma: Responder, pro: Responder) -> dict[str, BudgetedLLM]:
    budget = LLMBudget(max_calls=10_000, max_cost_usd=100.0)
    return {
        "flash": BudgetedLLM(Fake("flash", flash), budget),
        "gemma": BudgetedLLM(Fake("gemma", gemma), budget),
        "pro": BudgetedLLM(Fake("pro", pro), budget),
    }


def by_text(prompt: str) -> str:
    """A label that depends only on the item text, so two models given it agree."""
    return reply(
        ("duplicate", "same_role_other_location", "same_company_other_role", "unrelated")[
            len(prompt) % 4
        ]
    )


def test_inputs_are_seeded_and_free_of_personal_data() -> None:
    first = silver_postings(20, seed=3)
    assert first == silver_postings(20, seed=3)
    assert first != silver_postings(20, seed=4)
    blob = json.dumps([p.fields for p in first]) + json.dumps(pair_inputs(8, seed=3))
    assert "@" not in blob
    assert "http" not in blob


@pytest.mark.asyncio
async def test_agreeing_labellers_freeze_a_set_with_a_valid_manifest(tmp_path: Path) -> None:
    cast = clients(by_text, by_text, by_text)
    report = await run_stage(
        "dedup", tmp_path, cast, LabelCache(tmp_path / "c.jsonl"), size=12, seed=0
    )
    assert report.frozen
    assert report.kappa_min == 1.0
    manifest = GoldenManifest.model_validate_json((tmp_path / "dedup" / MANIFEST_NAME).read_text())
    assert [m.family for m in manifest.labellers] == ["gemini", "gemma"]
    lines = (tmp_path / "dedup" / "golden.jsonl").read_text().splitlines()
    items = [GoldenItem.model_validate_json(line) for line in lines]
    assert len(items) == 12
    assert {i.split.value for i in items} == {"dev", "held_out"}
    assert all(i.labels["is_duplicate"] == (i.labels["relation"] == "duplicate") for i in items)


@pytest.mark.asyncio
async def test_low_kappa_is_reported_and_not_frozen(tmp_path: Path) -> None:
    def contrary(prompt: str) -> str:
        return reply("unrelated" if len(prompt) % 4 else "duplicate")

    def other(prompt: str) -> str:
        return reply("same_role_other_location")

    cast = clients(contrary, other, lambda p: reply("duplicate", 0.9))
    report = await run_stage(
        "dedup", tmp_path, cast, LabelCache(tmp_path / "c.jsonl"), size=12, seed=0
    )
    assert not report.frozen
    assert "kappa below 0.6" in report.reason
    assert not (tmp_path / "dedup" / "golden.jsonl").exists()
    assert (tmp_path / "dedup" / "results" / "labelling.json").is_file()


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        ("none", "none", (None, None)),
        ("55", "70", (55_000, 70_000)),
        ("70", "55", None),
        ("none", "55", None),
    ],
)
def test_salary_labels_must_be_consistent(
    low: str, high: str, expected: tuple[int, int] | None
) -> None:
    assert _salary(low, high) == expected


@pytest.mark.asyncio
async def test_attribute_posting_with_contradictory_salary_is_left_out(tmp_path: Path) -> None:
    def answer(prompt: str) -> str:
        if "salary minimum" in prompt:
            return reply("80")
        if "salary maximum" in prompt:
            return reply("60")
        return reply("other" if "role family" in prompt else "unknown")

    cast = clients(answer, answer, answer)
    report = await run_stage(
        "attributes", tmp_path, cast, LabelCache(tmp_path / "c.jsonl"), size=4, seed=0
    )
    assert report.items_out == 0
    assert not report.frozen
