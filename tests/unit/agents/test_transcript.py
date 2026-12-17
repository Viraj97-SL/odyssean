"""FR-11, NFR-3, T-59: one JSONL record per step, hashes and redacted arguments, no secrets."""

import json
from pathlib import Path

import pytest

from odyssean.agents.transcript import (
    TranscriptLeakError,
    TranscriptWriter,
    hash_json,
    read_transcript,
    redact_arguments,
)

CANARY_CV = "Jane Canary-Doe, jane.canary@example.org, +44 7700 900123"
CANARY_KEY = "AIzaSyCANARY-0123456789abcdef"


def _write_run(path: Path) -> None:
    writer = TranscriptWriter(path, run_id="run-1", sensitive_values=(CANARY_CV, CANARY_KEY))
    writer.record(
        "llm_call",
        model_id="m",
        prompt_hash="p" * 64,
        input_tokens=10,
        output_tokens=5,
        cost_usd=0.001,
        latency_ms=12,
    )
    writer.record(
        "tool_call",
        tool_name="fetch_page",
        arguments={"url": CANARY_CV, "limit": 5},
        safe_argument_keys=frozenset({"limit"}),
    )
    writer.record("tool_result", tool_name="fetch_page", result={"text": CANARY_CV})
    writer.record("refusal", tool_name="submit", outcome="refused")
    writer.record("final", result={"summary": CANARY_KEY}, outcome="completed")


def test_one_record_per_step_no_canary(tmp_path: Path) -> None:
    """FR-11: five steps give five records, numbered, hashed, and free of planted canaries."""
    path = tmp_path / "t.jsonl"
    _write_run(path)
    raw = path.read_text(encoding="utf-8")
    assert CANARY_CV not in raw
    assert CANARY_KEY not in raw
    assert "canary" not in raw.casefold()

    records = read_transcript(path)
    assert [r.step for r in records] == [1, 2, 3, 4, 5]
    assert [r.kind for r in records] == ["llm_call", "tool_call", "tool_result", "refusal", "final"]
    assert len(raw.strip().splitlines()) == 5
    call = records[1]
    assert call.arguments_hash == hash_json({"url": CANARY_CV, "limit": 5})
    assert call.redacted_arguments == {"url": f"<redacted:str:{len(CANARY_CV)}>", "limit": "5"}
    assert records[2].result_hash == hash_json({"text": CANARY_CV})
    assert records[0].input_tokens == 10
    assert all(r.run_id == "run-1" for r in records)


def test_safe_value_containing_a_sensitive_value_is_refused(tmp_path: Path) -> None:
    """Defence in depth: even an allow-listed argument cannot carry a known sensitive value."""
    writer = TranscriptWriter(tmp_path / "t.jsonl", run_id="r", sensitive_values=(CANARY_CV,))
    with pytest.raises(TranscriptLeakError):
        writer.record(
            "tool_call",
            tool_name="t",
            arguments={"q": f"about {CANARY_CV}"},
            safe_argument_keys=frozenset({"q"}),
        )
    assert not (tmp_path / "t.jsonl").exists() or (tmp_path / "t.jsonl").read_text() == ""


def test_redact_arguments_shapes() -> None:
    redacted = redact_arguments(
        {"n": 3, "flag": True, "text": "x" * 10, "nested": {"a": 1}, "items": [1, 2], "Bad Key": 1},
        safe_keys=frozenset({"n", "flag"}),
    )
    assert redacted == {
        "n": "3",
        "flag": "True",
        "text": "<redacted:str:10>",
        "nested": "<redacted:dict:1>",
        "items": "<redacted:list:2>",
        "<key>": "<redacted:int>",
    }


def test_long_safe_string_is_not_kept() -> None:
    assert redact_arguments({"q": "y" * 500}, safe_keys=frozenset({"q"})) == {
        "q": "<redacted:str:500>"
    }


def test_hash_is_order_independent_and_stable() -> None:
    assert hash_json({"a": 1, "b": 2}) == hash_json({"b": 2, "a": 1})
    assert len(hash_json(None)) == 64


def test_invalid_tool_name_refused(tmp_path: Path) -> None:
    writer = TranscriptWriter(tmp_path / "t.jsonl", run_id="r")
    with pytest.raises(ValueError, match="tool_name"):
        writer.record("tool_call", tool_name="Jane Canary-Doe")


def test_lines_are_valid_json(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    _write_run(path)
    for line in path.read_text(encoding="utf-8").splitlines():
        assert isinstance(json.loads(line), dict)
