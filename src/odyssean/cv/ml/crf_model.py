"""The role-header sequence tagger (EXP-018 arm A2): a linear-chain CRF via python-crfsuite.

It tags the tokens of a role header (`Senior Data Scientist at Cathcart and Wynn LLP`) as TITLE,
EMPLOYER, DATE, LOCATION or O, and answers one question for the rule parser: which half of the
header is the title. It replaces only the title-versus-employer heuristic in `cv.titles`; the
header is still found and split by the rules. The model file is the native CRFsuite format (no
pickle). LOCATION is labelled from a short list of UK place names only, because the truth files
carry no location, so it is a weak class.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from odyssean.cv.dates import find_date_range
from odyssean.cv.titles import STRONG_ORGANISATION, TITLE_NOUNS, WEAK_ORGANISATION

TAGS: Final = ("TITLE", "EMPLOYER", "DATE", "LOCATION", "O")
_TOKEN: Final = re.compile(r"[^\W_][\w'’&.-]*|[^\w\s]", re.UNICODE)
_PLACES: Final = frozenset(
    {"london", "manchester", "birmingham", "leeds", "glasgow", "edinburgh", "bristol", "liverpool",
     "sheffield", "cardiff", "belfast", "cambridge", "oxford", "newcastle", "nottingham", "remote",
     "uk"}
)  # fmt: skip
_SEPARATORS: Final = frozenset({"|", "-", "–", "—", "@", ",", "(", ")", "/", ":"})
_MARGIN: Final = 0.5  # soft-vote difference below which the tagger has no opinion
_AT: Final = re.compile(r"\s(?:at|@)\s")


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


def tokenize(line: str) -> list[Token]:
    return [Token(m.group(), m.start(), m.end()) for m in _TOKEN.finditer(line)]


def _shape(word: str) -> str:
    if word.isdigit():
        return "d"
    if word.isupper():
        return "X"
    if word[:1].isupper():
        return "Xx"
    return "x" if word.isalpha() else "o"


def _token_flags(word: str) -> list[str]:
    low = word.casefold()
    flags = [f"shape={_shape(word)}"]
    if low in TITLE_NOUNS:
        flags.append("titlenoun")
    if STRONG_ORGANISATION.fullmatch(word) or STRONG_ORGANISATION.fullmatch(word + "."):
        flags.append("orgstrong")
    if WEAK_ORGANISATION.fullmatch(word) or WEAK_ORGANISATION.fullmatch(word + "."):
        flags.append("orgweak")
    if low in _PLACES:
        flags.append("place")
    if low in _SEPARATORS:
        flags.append("sep")
    return flags


def token_features(tokens: Sequence[Token], index: int, line: str) -> list[str]:
    """CRFsuite attribute strings for one token: its own, its neighbours' and the line's."""
    word = tokens[index].text
    low = word.casefold()
    feats = [
        "bias",
        f"w={low}",
        f"suf3={low[-3:]}",
        f"pre3={low[:3]}",
        f"pos={min(index, 3)}",
        f"rpos={min(len(tokens) - 1 - index, 3)}",
        *_token_flags(word),
        f"sepbefore={sum(1 for t in tokens[:index] if t.text.casefold() in _SEPARATORS)}",
        f"bar={' | ' in line}",
        f"at={bool(_AT.search(line))}",
        f"paren={'(' in line}",
    ]
    for offset in (-2, -1, 1, 2):
        j = index + offset
        if 0 <= j < len(tokens):
            other = tokens[j].text
            feats.append(f"{offset:+d}w={other.casefold()}")
            feats.extend(f"{offset:+d}{flag}" for flag in _token_flags(other))
        else:
            feats.append(f"{offset:+d}edge")
    return feats


def sequence_features(line: str) -> list[list[str]]:
    tokens = tokenize(line)
    return [token_features(tokens, i, line) for i in range(len(tokens))]


def _find_run(tokens: Sequence[Token], target: Sequence[Token]) -> int | None:
    """Index where the casefolded `target` tokens appear as a run in `tokens`, else None."""
    want = [t.text.casefold() for t in target]
    have = [t.text.casefold() for t in tokens]
    for i in range(len(have) - len(want) + 1):
        if have[i : i + len(want)] == want:
            return i
    return None


def tag_header(line: str, title: str, employer: str) -> list[str] | None:
    """Token tags of `line` from its truth title and employer; None when either is not in it
    as a whole run (a header that wrapped over two lines)."""
    tokens = tokenize(line)
    tags = ["O"] * len(tokens)
    for label, value in (("TITLE", title), ("EMPLOYER", employer)):
        target = tokenize(value)
        at = _find_run(tokens, target) if target else None
        if at is None:
            return None
        for i in range(at, at + len(target)):
            tags[i] = label
    found = find_date_range(line, allow_single_year=True)
    if found is not None:
        for i, token in enumerate(tokens):
            if token.start >= found.begin and token.end <= found.finish:
                tags[i] = "DATE"
    for i, token in enumerate(tokens):
        if tags[i] == "O" and token.text.casefold() in _PLACES:
            tags[i] = "LOCATION"
    return tags


def header_examples(
    lines: Sequence[str], labels: Sequence[str], truth: dict[str, Any]
) -> list[tuple[list[list[str]], list[str]]]:
    """Training sequences from one CV: each ROLE_HEADER line that holds a truth role's title and
    employer whole, once as it stands and once with its date range cut out (the parser hands the
    tagger the header without its dates)."""
    examples: list[tuple[list[list[str]], list[str]]] = []
    for line, label in zip(lines, labels, strict=True):
        if label != "ROLE_HEADER":
            continue
        for role in truth.get("roles", []):
            tags = tag_header(line, role["title"], role["employer"])
            if tags is None:
                continue
            examples.append((sequence_features(line), tags))
            found = find_date_range(line, allow_single_year=True)
            if found is not None:
                rest = f"{line[: found.begin]} {line[found.finish :]}".strip(" ,;|-–—:")
                again = tag_header(re.sub(r"\s+", " ", rest), role["title"], role["employer"])
                if again is not None:
                    examples.append((sequence_features(re.sub(r"\s+", " ", rest)), again))
            break
    return examples


def train_crf(examples: Sequence[tuple[list[list[str]], list[str]]], path: Path) -> None:
    """Fit a CRF (L-BFGS, c1 = c2 = 0.1, 150 iterations) and write the CRFsuite model file."""
    import pycrfsuite

    trainer = pycrfsuite.Trainer(verbose=False)
    for features, tags in examples:
        trainer.append(features, tags)
    trainer.set_params(
        {"c1": 0.1, "c2": 0.1, "max_iterations": 150, "feature.possible_transitions": True}
    )
    trainer.train(str(path))


class HeaderTagger:
    """Loads a CRFsuite model and scores which half of a role header is the title."""

    def __init__(self, path: Path) -> None:
        import pycrfsuite

        self._tagger = pycrfsuite.Tagger()
        self._tagger.open(str(path))

    def tags(self, line: str) -> list[tuple[Token, str]]:
        tokens = tokenize(line)
        if not tokens:
            return []
        self._tagger.set(sequence_features(line))
        return list(zip(tokens, self._tagger.tag(), strict=True))

    def title_first(self, header: str, first: str, second: str) -> bool | None:
        """True when the title is the first half, False when it is the second, None on a tie.

        Soft vote: the marginal probability of TITLE in one half plus that of EMPLOYER in the
        other, against the opposite reading."""
        tokens = tokenize(header)
        cut = header.find(first) + len(first) if first and first in header else None
        if not tokens or cut is None:
            return None
        self._tagger.set(sequence_features(header))
        score = 0.0
        for i, token in enumerate(tokens):
            title = self._tagger.marginal("TITLE", i)
            employer = self._tagger.marginal("EMPLOYER", i)
            score += (title - employer) if token.start < cut else (employer - title)
        return None if abs(score) < _MARGIN else score > 0
