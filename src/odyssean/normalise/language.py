"""Language detection for postings (FR-16): a small stop-word heuristic, no dependency.

Good enough to flag clearly non-English postings (the UK-focused pipeline mostly sees English).
Short or vocabulary-only text (a list of tool names) returns None instead of a guess.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Final

_SAMPLE_CHARS: Final = 3_000
_MIN_TOKENS: Final = 15
_MIN_SHARE: Final = 0.12  # stop-word hits as a share of tokens
_MIN_LEAD: Final = 1.4  # best score must beat the runner-up by this factor
_WORD = re.compile(r"[^\W\d_]+")


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_STOPWORDS: Final[dict[str, frozenset[str]]] = {
    "en": _words(
        "the and of to in for with you we our will your are is be as on or this that have "
        "from by an at it their about"
    ),
    "de": _words(
        "und der die das mit für von den zu ist wir sie ein eine auf im bei als oder werden "
        "nicht auch ihre unser unsere dem des sich aus nach"
    ),
    "fr": _words(
        "et de la le les des du un une pour avec vous nous dans est sur que au aux votre "
        "notre vos nos ou qui par plus sont"
    ),
    "es": _words(
        "y el los las para con por que del una su nuestro nuestra nuestros somos trabajarás "
        "tendrás como más al se sobre son ser"
    ),
    "it": _words(
        "e di il per con che del della nel sono gli le una nostro nostra lavorerai alla "
        "come più dei delle non siamo"
    ),
    "nl": _words(
        "en de het een van voor met je wij zijn op te dat bij ons onze als naar ook door jij maar"
    ),
    "pt": _words(
        "e de o os as para com um uma em que do da no na nós você vocês nosso nossa são "
        "mais como pelo pela"
    ),
}


def _scores(tokens: list[str]) -> dict[str, float]:
    total = len(tokens)
    counts = Counter(tokens)  # one pass over the tokens, then a lookup per stop word
    return {
        code: sum(counts[word] for word in words if word in counts) / total
        for code, words in _STOPWORDS.items()
    }


def detect_language(text: str) -> str | None:
    """Return an ISO 639-1 code for the dominant language, or None if it cannot be told."""
    tokens = [word.casefold() for word in _WORD.findall(text[:_SAMPLE_CHARS])]
    if len(tokens) < _MIN_TOKENS:
        return None
    ranked = sorted(_scores(tokens).items(), key=lambda item: item[1], reverse=True)
    (best_code, best), (_, runner_up) = ranked[0], ranked[1]
    if best < _MIN_SHARE or best < runner_up * _MIN_LEAD:
        return None
    return best_code
