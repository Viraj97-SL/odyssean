"""FR-13, NFR-9, T-66: record and replay of LLM calls, offline by default, no secrets stored."""

import json
import socket
from pathlib import Path

import pytest

from odyssean.llm.protocol import LLMClient, LLMResponse
from odyssean.llm.recording import (
    RecordingClient,
    RecordingLeakError,
    RecordingMissError,
    RecordingStore,
    recording_key,
)

PROMPT = "Classify: senior ML engineer, London"
SECRET = "sk-test-CANARY-0123456789"


class _Inner:
    name = "fake"
    enabled = True

    def __init__(self, text: str = "answer") -> None:
        self.calls = 0
        self._text = text

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(text=self._text, input_tokens=7, output_tokens=3, cost_usd=0.002)


def _client(tmp_path: Path, **kwargs: object) -> RecordingClient:
    return RecordingClient(
        store=RecordingStore(tmp_path),
        provider="fake",
        model="m-1",
        **kwargs,  # type: ignore[arg-type]
    )


async def test_replay_offline_and_miss_raises(tmp_path: Path) -> None:
    """FR-13: a recorded call replays with sockets disabled; a missing key raises."""
    inner = _Inner()
    recorder = _client(tmp_path, mode="record", inner=inner)
    recorded = await recorder.complete(PROMPT, max_output_tokens=100)
    assert inner.calls == 1

    replayer = _client(tmp_path, prompt_hash="")  # default mode is replay, no inner client
    assert replayer.mode == "replay"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket.socket, "connect", _forbidden)
        replayed = await replayer.complete(PROMPT, max_output_tokens=100)
    assert replayed == recorded
    assert inner.calls == 1

    with pytest.raises(RecordingMissError) as miss:
        await replayer.complete("a different prompt", max_output_tokens=100)
    assert PROMPT not in str(miss.value)
    assert "a different prompt" not in str(miss.value)


def _forbidden(*args: object, **kwargs: object) -> None:
    raise AssertionError("network used in replay")


@pytest.mark.parametrize(
    "change",
    [
        {"provider": "other"},
        {"model": "m-2"},
        {"prompt_hash": "b" * 64},
        {"sampling": {"temperature": 0.7}},
    ],
)
async def test_key_depends_on_every_field(tmp_path: Path, change: dict[str, object]) -> None:
    await _client(tmp_path, mode="record", inner=_Inner(), prompt_hash="a" * 64).complete(PROMPT)
    kwargs: dict[str, object] = {"provider": "fake", "model": "m-1", "prompt_hash": "a" * 64}
    kwargs.update(change)
    other = RecordingClient(store=RecordingStore(tmp_path), **kwargs)  # type: ignore[arg-type]
    with pytest.raises(RecordingMissError):
        await other.complete(PROMPT)


async def test_max_output_tokens_is_part_of_the_key(tmp_path: Path) -> None:
    await _client(tmp_path, mode="record", inner=_Inner()).complete(PROMPT, max_output_tokens=10)
    with pytest.raises(RecordingMissError):
        await _client(tmp_path).complete(PROMPT, max_output_tokens=20)


async def test_recording_file_is_json_without_prompt_text(tmp_path: Path) -> None:
    await _client(tmp_path, mode="record", inner=_Inner()).complete(PROMPT)
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["response"]["text"] == "answer"
    assert PROMPT not in files[0].read_text(encoding="utf-8")
    assert files[0].stem == recording_key(
        provider="fake",
        model="m-1",
        prompt_hash="",
        sampling={},
        input_text=PROMPT,
        max_output_tokens=None,
    )


async def test_secret_in_response_is_refused_and_not_written(tmp_path: Path) -> None:
    """NFR-3: a recording containing a registered secret is never written."""
    recorder = _client(
        tmp_path, mode="record", inner=_Inner(f"your key is {SECRET}"), sensitive_values=(SECRET,)
    )
    with pytest.raises(RecordingLeakError):
        await recorder.complete(PROMPT)
    assert list(tmp_path.glob("*.json")) == []


async def test_record_mode_requires_inner_client(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="inner"):
        _client(tmp_path, mode="record")


async def test_satisfies_protocol_and_reports_enabled(tmp_path: Path) -> None:
    client = _client(tmp_path)
    assert isinstance(client, LLMClient)
    assert client.enabled is True
    assert client.name == "fake"
