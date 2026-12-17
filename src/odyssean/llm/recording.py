"""Record and replay `LLMClient` calls so tests and evals run offline (FR-13, NFR-9, T-66).

A recording is keyed by provider, model, prompt version hash, sampling settings, the output cap
and the hash of the input text. Only the hash of the input is stored, never the prompt. Replay
is the default; a missing key raises `RecordingMissError` and no network call can be made, since
a replay client holds no inner client.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from odyssean.llm.protocol import LLMClient, LLMError, LLMResponse

Mode = Literal["replay", "record"]
SamplingValue = str | int | float | bool | None
NO_PROMPT_HASH: Final = ""


class RecordingMissError(LLMError):
    """No recording matches this call; re-record deliberately or fix the input."""


class RecordingLeakError(LLMError):
    """A recording would contain a registered sensitive value; nothing was written."""


class Recording(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: str
    model: str
    prompt_hash: str
    sampling: dict[str, SamplingValue]
    max_output_tokens: int | None
    input_hash: str
    response: LLMResponse


def recording_key(
    *,
    provider: str,
    model: str,
    prompt_hash: str,
    sampling: Mapping[str, SamplingValue],
    input_text: str,
    max_output_tokens: int | None,
) -> str:
    fields = {
        "provider": provider,
        "model": model,
        "prompt_hash": prompt_hash,
        "sampling": dict(sampling),
        "max_output_tokens": max_output_tokens,
        "input_hash": hashlib.sha256(input_text.encode("utf-8")).hexdigest(),
    }
    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class RecordingStore:
    """One JSON file per recording, named by its key."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory

    def get(self, key: str) -> Recording | None:
        path = self._dir / f"{key}.json"
        if not path.is_file():
            return None
        try:
            return Recording.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValidationError) as exc:
            raise RecordingMissError(f"recording {key[:12]} is unreadable") from exc

    def put(self, key: str, recording: Recording, sensitive_values: Iterable[str]) -> None:
        text = recording.model_dump_json(indent=2)
        folded = text.casefold()
        if any(v and v.casefold() in folded for v in sensitive_values):
            raise RecordingLeakError("recording holds a registered sensitive value; not written")
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._dir / f"{key}.json.tmp"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self._dir / f"{key}.json")


@dataclass
class RecordingClient:
    """An `LLMClient` that replays recordings, or records an inner client's answers."""

    store: RecordingStore
    provider: str
    model: str
    mode: Mode = "replay"
    inner: LLMClient | None = None
    prompt_hash: str = NO_PROMPT_HASH
    sampling: Mapping[str, SamplingValue] = field(default_factory=dict)
    sensitive_values: tuple[str, ...] = ()
    enabled: bool = field(default=True, init=False)

    def __post_init__(self) -> None:
        if self.mode == "record" and self.inner is None:
            raise ValueError("record mode needs an inner client")

    @property
    def name(self) -> str:
        return self.provider

    @property
    def replays(self) -> bool:
        """True when answers come from recordings rather than a provider (a cache hit)."""
        return self.mode == "replay"

    def with_prompt_hash(self, prompt_hash: str) -> RecordingClient:
        """A copy bound to another prompt version hash (same store and mode)."""
        return RecordingClient(
            store=self.store,
            provider=self.provider,
            model=self.model,
            mode=self.mode,
            inner=self.inner,
            prompt_hash=prompt_hash,
            sampling=self.sampling,
            sensitive_values=self.sensitive_values,
        )

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        key = recording_key(
            provider=self.provider,
            model=self.model,
            prompt_hash=self.prompt_hash,
            sampling=self.sampling,
            input_text=prompt,
            max_output_tokens=max_output_tokens,
        )
        if self.mode == "replay":
            return self._replay(key)
        assert self.inner is not None  # noqa: S101  guaranteed by __post_init__
        response = await self.inner.complete(prompt, max_output_tokens=max_output_tokens)
        recording = Recording(
            provider=self.provider,
            model=self.model,
            prompt_hash=self.prompt_hash,
            sampling=dict(self.sampling),
            max_output_tokens=max_output_tokens,
            input_hash=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            response=response,
        )
        self.store.put(key, recording, self.sensitive_values)
        return response

    def _replay(self, key: str) -> LLMResponse:
        recording = self.store.get(key)
        if recording is None:
            raise RecordingMissError(
                f"no recording for key {key[:12]} (provider={self.provider}, model={self.model}, "
                f"prompt_hash={self.prompt_hash[:12] or '-'}); record it deliberately"
            )
        return recording.response
