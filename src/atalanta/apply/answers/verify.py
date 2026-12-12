"""Rule-based answer verifier, the mandatory floor (FR-17; AC-17; T-42).

An LLM-proposed answer is `ready` only if it has at least one citation, every citation resolves to
the `AnswerContext`, the answer fits the field's length limit, and every number, date, employer,
tool and metric it states appears in a cited span. Anything else becomes `needs_user` with a
reason and is never filled. An optional stronger verifier (A48) may only tighten this result.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from atalanta.apply.answers.context import AnswerContext
from atalanta.apply.schema.models import Citation, FieldPlan, ProposedAnswer

_NUMBER: Final = re.compile(r"[£$€]?\d[\d,.]*\s*(?:%|k|m|bn|x)?(?![\w])", re.IGNORECASE)
_WORD: Final = re.compile(r"[A-Za-z][A-Za-z0-9+#.'-]*[A-Za-z0-9+#]|[A-Za-z]")
_MONTHS: Final = frozenset(
    [
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    ]
)
# Words that may start a sentence or be capitalised without naming a claim-bearing entity.
_COMMON: Final = frozenset(
    [
        "a",
        "about",
        "after",
        "all",
        "also",
        "an",
        "and",
        "are",
        "as",
        "at",
        "based",
        "because",
        "before",
        "both",
        "but",
        "by",
        "can",
        "currently",
        "during",
        "each",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "i'd",
        "i'm",
        "i've",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "led",
        "more",
        "most",
        "my",
        "of",
        "on",
        "one",
        "or",
        "our",
        "over",
        "particularly",
        "recently",
        "since",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "this",
        "through",
        "to",
        "under",
        "until",
        "using",
        "was",
        "we",
        "were",
        "when",
        "where",
        "which",
        "while",
        "who",
        "with",
        "within",
        "would",
        "your",
        "across",
        "around",
        "between",
        "early",
        "first",
        "last",
        "new",
        "now",
        "one",
        "two",
        "three",
        "also",
        "still",
        "just",
        "mainly",
        "especially",
        "previously",
        "later",
        "today",
    ]
)
_STEM_LEN: Final = 5
DEFAULT_MAX_CHARS: Final = 2000


def _words(text: str) -> list[tuple[str, bool]]:
    """Words with a flag that is True when the word starts a sentence."""
    found: list[tuple[str, bool]] = []
    for match in _WORD.finditer(text):
        before = text[: match.start()].rstrip()
        found.append((match.group(0), not before or before[-1] in ".!?:;"))
    return found


def _norm_number(raw: str) -> str:
    return re.sub(r"[\s,]", "", raw).rstrip(".").casefold()


def _numbers(text: str) -> set[str]:
    return {_norm_number(m.group(0)) for m in _NUMBER.finditer(text)}


def _word_set(text: str) -> set[str]:
    return {w.casefold().rstrip(".") for w, _ in _words(text)}


def _is_entity(word: str, sentence_start: bool) -> bool:
    low = word.casefold().rstrip(".")
    if low in _COMMON or low in _MONTHS:
        return False
    if any(c.isdigit() for c in word) or any(c in "+#" for c in word):
        return True
    if any(c.isupper() for c in word[1:]):
        return True  # PyTorch, GPT, MLflow
    if not word[0].isupper():
        return False
    return not (sentence_start and low.endswith("ly"))


def _supported(word: str, cited_words: set[str]) -> bool:
    low = word.casefold().rstrip(".")
    return low in cited_words or (len(low) > _STEM_LEN and low.rstrip("s") in cited_words)


def unsupported_claims(
    answer: str, cited_text: str, extra_entities: Iterable[str] = ()
) -> list[str]:
    """Return numbers and entities stated in `answer` that `cited_text` does not contain."""
    cited_words = _word_set(cited_text)
    cited_numbers = _numbers(cited_text)
    missing = sorted(n for n in _numbers(answer) if n not in cited_numbers)
    watched = {e.casefold() for e in extra_entities}
    seen: set[str] = set()
    for word, sentence_start in _words(answer):
        low = word.casefold().rstrip(".")
        if low in seen or _supported(word, cited_words):
            continue
        if _is_entity(word, sentence_start) or low in watched:
            seen.add(low)
            missing.append(word)
    return missing


def _needs_user(field_id: str, reason: str, answer: ProposedAnswer | None = None) -> FieldPlan:
    confidence = answer.confidence if answer else None
    return FieldPlan(
        field_id=field_id,
        status="needs_user",
        value=None,
        origin="llm_answer",
        confidence=confidence,
        reason=reason,
    )


def _resolve(answer: ProposedAnswer, context: AnswerContext) -> tuple[list[Citation], str | None]:
    resolved: list[Citation] = []
    for citation in answer.citations:
        snippet = context.resolve(citation.ref)
        if snippet is None:
            return [], f"citation does not resolve: {citation.ref}"
        resolved.append(citation.model_copy(update={"quote": snippet.text}))
    return resolved, None


def verify_answer(
    field_id: str,
    answer: ProposedAnswer,
    context: AnswerContext,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    extra_entities: Iterable[str] = (),
) -> FieldPlan:
    """Decide whether a proposed answer may be shown as `ready`; fail closed otherwise."""
    if answer.abstain:
        return _needs_user(field_id, f"abstained: {answer.reason or 'no reason given'}", answer)
    value = (answer.value or "").strip()
    if not value:
        return _needs_user(field_id, "empty answer", answer)
    if not answer.citations:
        return _needs_user(field_id, "missing citation", answer)
    citations, problem = _resolve(answer, context)
    if problem:
        return _needs_user(field_id, problem, answer)
    if len(value) > max_chars:
        return _needs_user(field_id, f"over length limit ({len(value)} > {max_chars})", answer)
    cited_text = " ".join(c.quote or "" for c in citations)
    entities = (
        *extra_entities,
        *(s.text for s in context.snippets if s.snippet_id[:6] == "skill:"),
    )
    missing = unsupported_claims(value, cited_text, entities)
    if missing:
        return _needs_user(field_id, "unsupported claim: " + ", ".join(missing), answer)
    return FieldPlan(
        field_id=field_id,
        status="ready",
        value=value,
        origin="llm_answer",
        confidence=answer.confidence,
        citations=citations,
    )
