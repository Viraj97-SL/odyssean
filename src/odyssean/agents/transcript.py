"""Run transcripts: one JSONL record per step, hashes and shapes instead of content (FR-11).

A transcript never holds prompt, CV, posting or tool-result text. Arguments are reduced to a
type and length unless the caller declares a key safe, and even a safe value that contains a
known sensitive value is refused (NFR-3, T-59).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

StepKind = Literal["llm_call", "tool_call", "tool_result", "refusal", "final"]

KEY_PATTERN: Final = re.compile(r"[a-z_][a-z0-9_]{0,40}")
TOOL_NAME_PATTERN: Final = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
MAX_SAFE_VALUE_CHARS: Final = 64
_SCALARS: Final = (str, int, float, bool)


class TranscriptLeakError(ValueError):
    """A record would have contained a known sensitive value."""


class TranscriptRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    step: int = Field(ge=1)
    kind: StepKind
    tool_name: str | None = None
    arguments_hash: str | None = None
    redacted_arguments: dict[str, str] | None = None
    result_hash: str | None = None
    model_id: str | None = None
    prompt_hash: str | None = None
    protocol_hash: str | None = None
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    outcome: str | None = None


def hash_json(value: object) -> str:
    """SHA-256 of the canonical JSON form (sorted keys), independent of key order."""
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _shape(value: object) -> str:
    kind = type(value).__name__
    if isinstance(value, str | list | tuple | dict | set):
        return f"<redacted:{kind}:{len(value)}>"
    return f"<redacted:{kind}>"


def redact_arguments(
    arguments: Mapping[str, object], *, safe_keys: frozenset[str]
) -> dict[str, str]:
    """Keep only short scalar values of declared-safe keys; everything else becomes its shape."""
    redacted: dict[str, str] = {}
    for key, value in arguments.items():
        name = key if KEY_PATTERN.fullmatch(key) else "<key>"
        keep = (
            key in safe_keys
            and isinstance(value, _SCALARS)
            and len(str(value)) <= MAX_SAFE_VALUE_CHARS
        )
        redacted[name] = str(value) if keep else _shape(value)
    return redacted


class TranscriptWriter:
    """Appends one JSONL line per step and flushes it, so a crash keeps a partial transcript."""

    def __init__(self, path: Path, *, run_id: str, sensitive_values: Iterable[str] = ()) -> None:
        self._path = path
        self._run_id = run_id
        self._sensitive = tuple(v.casefold() for v in sensitive_values if v)
        self._step = 0

    def record(
        self,
        kind: StepKind,
        *,
        tool_name: str | None = None,
        arguments: Mapping[str, object] | None = None,
        safe_argument_keys: frozenset[str] = frozenset(),
        result: object = None,
        **fields: Any,
    ) -> TranscriptRecord:
        if tool_name is not None and not TOOL_NAME_PATTERN.fullmatch(tool_name):
            raise ValueError("tool_name must match the tool-name pattern")
        record = TranscriptRecord(
            run_id=self._run_id,
            step=self._step + 1,
            kind=kind,
            tool_name=tool_name,
            arguments_hash=None if arguments is None else hash_json(dict(arguments)),
            redacted_arguments=(
                None
                if arguments is None
                else redact_arguments(arguments, safe_keys=safe_argument_keys)
            ),
            result_hash=None if result is None else hash_json(result),
            **fields,
        )
        line = record.model_dump_json()
        self._refuse_leaks(line)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        self._step += 1
        return record

    def _refuse_leaks(self, line: str) -> None:
        haystack = " ".join(line.split()).casefold()
        if any(" ".join(value.split()) in haystack for value in self._sensitive):
            raise TranscriptLeakError("a record contains a known sensitive value; not written")


def read_transcript(path: Path) -> list[TranscriptRecord]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [TranscriptRecord.model_validate_json(line) for line in lines if line.strip()]
