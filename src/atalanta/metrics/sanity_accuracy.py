"""Per-labeller accuracy on the synthetic sanity subset (TEST_STRATEGY 5.2 step 5, T75).

The sanity items carry labels known by construction, so a labeller's agreement with them is real
accuracy (unlike labeller-vs-labeller agreement, which hides shared errors). A task is one
single-label question about the items of a stage, named `<stage>.<label key>`, for example
`attributes.seniority`. `collect_answers` asks a participant through the same injection-safe
prompt and schema validation as the labelling tool; `accuracy_by_labeller` scores a file of
answers, so the baseline report needs no live model.

Answers file shape: `{task: {labeller_id: {item_id: label}}}`. An unanswered item counts as wrong.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from atalanta.metrics.baseline_models import LabellerAccuracy
from atalanta.metrics.datasets import LoadedSet
from atalanta.metrics.labelling import LabelCache, LabelItem, Participant
from atalanta.metrics.labelling_prompts import (
    LabelTask,
    OutputParseError,
    labeller_prompt,
    parse_output,
)

SanityAnswers = dict[str, dict[str, dict[str, str]]]
MAX_OUTPUT_TOKENS = 300
TASK_KEYS: frozenset[str] = frozenset(
    {"role_family", "seniority", "work_model", "offers_sponsorship", "is_duplicate"}
)
_ANSWERS = TypeAdapter(SanityAnswers)


class AnswersFileError(ValueError):
    """The sanity-answers file is not valid JSON of the documented shape."""


def load_answers(path: Path) -> SanityAnswers:
    try:
        return _ANSWERS.validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, ValueError) as exc:
        raise AnswersFileError(
            "sanity answers file is not {task: {labeller: {item: label}}}"
        ) from exc


def truth_by_task(sanity: Sequence[LoadedSet]) -> dict[str, dict[str, str]]:
    """`{task: {item_id: true label}}` for the single-label questions in the sanity items."""
    tasks: dict[str, dict[str, str]] = {}
    for data in sanity:
        for item in data.items:
            for key in TASK_KEYS & item.labels.keys():
                tasks.setdefault(f"{data.stage}.{key}", {})[item.item_id] = label_text(
                    item.labels[key]
                )
    return tasks


def label_text(value: object) -> str:
    """How a true label is written in an answers file (`true`, `false`, `null` or the text)."""
    if value is None:
        return "null"
    return str(value).lower() if isinstance(value, bool) else str(value)


def accuracy_by_labeller(
    truth: Mapping[str, Mapping[str, str]], answers: Mapping[str, Mapping[str, Mapping[str, str]]]
) -> list[LabellerAccuracy]:
    """Accuracy of each labeller on each task it answered anything for (sorted, deterministic)."""
    rows: list[LabellerAccuracy] = []
    for task in sorted(answers.keys() & truth.keys()):
        expected = truth[task]
        for labeller in sorted(answers[task]):
            given = answers[task][labeller]
            correct = sum(given.get(i) == label for i, label in expected.items())
            rows.append(
                LabellerAccuracy(
                    task=task,
                    labeller=labeller,
                    items=len(expected),
                    answered=sum(i in given for i in expected),
                    correct=correct,
                    accuracy=round(correct / len(expected), 6),
                )
            )
    return rows


async def collect_answers(
    task: LabelTask,
    participant: Participant,
    items: Sequence[LabelItem],
    cache: LabelCache,
) -> dict[str, str]:
    """Ask one participant about each item; invalid or capped answers are simply left out."""
    answers: dict[str, str] = {}
    for item in items:
        prompt = labeller_prompt(task, item.fields)
        key = LabelCache.key(participant.spec.model_id, prompt)
        cached, output = cache.get(key)
        if not cached:
            response = await participant.llm.try_complete(
                prompt, max_output_tokens=MAX_OUTPUT_TOKENS
            )
            if response is None:
                break  # a budget cap: the rest stay unanswered
            try:
                output = parse_output(task, response.text)
            except OutputParseError:
                output = None
            cache.put(key, output)
        if output is not None:
            answers[item.item_id] = output.label
    return answers


def dump_answers(answers: SanityAnswers) -> str:
    return json.dumps(answers, sort_keys=True, indent=2)
