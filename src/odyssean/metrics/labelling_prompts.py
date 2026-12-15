"""Prompts and output schema for the silver-labelling tool (T73, TEST_STRATEGY 5.2).

Everything that comes from a posting, and every labeller reason (which is derived from a
posting), is untrusted data (CLAUDE.md, T-01 prompt injection). It is stripped of control and
invisible characters, bounded in length, JSON-encoded and placed between markers whose id is a
digest of the payload itself, so text inside the payload cannot forge the closing marker. The
model must answer with one JSON object, which `parse_output` validates against a schema; free
text, extra fields and labels outside the task's label set are rejected, never repaired.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from odyssean.metrics.agreement import prompt_sha256
from odyssean.privacy.fence import MARKER_WORD as _MARKER_WORD
from odyssean.privacy.fence import MAX_FIELD_CHARS as MAX_FIELD_CHARS
from odyssean.privacy.fence import clean_text as clean_text
from odyssean.privacy.fence import data_block
from odyssean.prompts.loader import load_prompt

MAX_REASON_CHARS: Final = 400


class LabelOutput(BaseModel):
    """The only shape a labeller or adjudicator may answer with."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str = Field(min_length=1, max_length=100)
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(max_length=MAX_REASON_CHARS)


class OutputParseError(ValueError):
    """The model's answer is not a valid `LabelOutput` for this task."""


class LabelTask(BaseModel):
    """A labelling task: its name, written rubric (with worked examples) and closed label set."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    rubric: str = Field(min_length=1)
    labels: tuple[str, ...] = Field(min_length=2)
    label_key: str = Field(default="label", min_length=1)


def _frame(task: LabelTask, *, adjudicator: bool) -> str:
    template = load_prompt(ADJUDICATOR_PROMPT if adjudicator else LABELLER_PROMPT, 1).text
    labels = ", ".join(json.dumps(label) for label in task.labels)
    return template.rstrip("\n").format(
        task_name=task.name, rubric=task.rubric, labels=labels, marker_word=_MARKER_WORD
    )


LABELLER_PROMPT: Final = "label_labeller"
ADJUDICATOR_PROMPT: Final = "label_adjudicator"


def template_text(task: LabelTask, *, adjudicator: bool) -> str:
    """The prompt with no item in it; this text is what the manifest hashes."""
    return _frame(task, adjudicator=adjudicator)


def template_sha256(task: LabelTask, *, adjudicator: bool) -> str:
    return prompt_sha256(template_text(task, adjudicator=adjudicator))


def labeller_prompt(task: LabelTask, item_fields: Mapping[str, str]) -> str:
    """Prompt for one independent labeller; it never contains another labeller's answer."""
    return f"{template_text(task, adjudicator=False)}\n\nItem:\n{data_block(item_fields)}\n"


def adjudicator_prompt(
    task: LabelTask,
    item_fields: Mapping[str, str],
    answers: Sequence[LabelOutput | None],
) -> str:
    """Prompt for the adjudicator: the item plus both labellers' answers (as untrusted data)."""
    shown = {
        f"labeller_{i}": (a.model_dump() if a is not None else "no valid answer")
        for i, a in enumerate(answers, start=1)
    }
    return (
        f"{template_text(task, adjudicator=True)}\n\nItem:\n{data_block(item_fields)}\n\n"
        f"Labeller answers:\n{data_block(shown)}\n"
    )


def parse_output(task: LabelTask, text: str) -> LabelOutput:
    """Validate a model answer; raise `OutputParseError` for anything off-schema."""
    start = text.find("{")
    if start < 0:
        raise OutputParseError("no JSON object in the answer")
    try:
        raw, _ = json.JSONDecoder().raw_decode(text[start:])
        output = LabelOutput.model_validate(raw)
    except (json.JSONDecodeError, ValidationError) as exc:
        raise OutputParseError("answer does not match the output schema") from exc
    if output.label not in task.labels:
        raise OutputParseError("label is not in the task's label set")
    return output
