"""FR-15 (AC-15, NFR-2): deterministic PII strip A (emails, phones, profile URLs, handles).

Recruiter and poster names are strip B (T22) and are not covered here.
"""

import re
import socket
import time

import pytest
from hypothesis import given
from hypothesis import strategies as st

from atalanta.pii import strip as strip_module
from atalanta.pii.strip import PII_TOKENS, strip_pii

_PLANTED = [
    # (posting text, PII substrings that must be gone)
    ("Contact jane.doe@example.com for details.", ["jane.doe@example.com"]),
    ("Email: Recruiter+AI@Talent-Co.co.uk today", ["Recruiter+AI@Talent-Co.co.uk"]),
    ("Send CVs to jane [at] example dot com asap", ["jane [at] example dot com"]),
    ("Send CVs to jane (at) example (dot) co (dot) uk", ["jane (at) example (dot) co (dot) uk"]),
    ("mail: jane AT example DOT com", ["jane AT example DOT com"]),
    ("write to jane{at}example.org", ["jane{at}example.org"]),
    ("write to jane [at] example.org", ["jane [at] example.org"]),
    ("Call 020 7946 0958 now", ["020 7946 0958"]),
    ("Call (020) 7946 0958 now", ["(020) 7946 0958"]),
    ("Call +44 20 7946 0958 now", ["+44 20 7946 0958"]),
    ("Call +44 (0)20 7946 0958 now", ["+44 (0)20 7946 0958"]),
    ("Call 07700 900123 now", ["07700 900123"]),
    ("Call 07700900123 now", ["07700900123"]),
    ("Call 0044 7700 900123 now", ["0044 7700 900123"]),
    ("Call 01632-960-001 now", ["01632-960-001"]),
    ("Call +1 415 555 0132 now", ["+1 415 555 0132"]),
    ("See https://www.linkedin.com/in/jane-doe-1234/ for me", ["linkedin.com/in/jane-doe-1234"]),
    ("See uk.linkedin.com/in/janedoe", ["linkedin.com/in/janedoe"]),
    ("Portfolio github.com/janedoe/ml-project here", ["github.com/janedoe"]),
    ("Follow https://twitter.com/janedoe_ml", ["twitter.com/janedoe_ml"]),
    ("Follow https://x.com/janedoe_ml", ["x.com/janedoe_ml"]),
    ("Book calendly.com/jane-doe/30min", ["calendly.com/jane-doe"]),
    ("Ping me @janedoe_ml on socials", ["@janedoe_ml"]),
    ("Telegram: janedoe99 or Signal: jane.doe", ["janedoe99", "jane.doe"]),
    ("Mastodon @jane@fosstodon.org", ["jane@fosstodon.org"]),
]


def _corpus() -> list[tuple[str, list[str]]]:
    framings = ["{}", "Apply now. {} Thanks!", "<p>{}</p>", "Line one\n{}\nLine three"]
    return [(framing.format(text), planted) for framing in framings for text, planted in _PLANTED]


def test_synthetic_corpus_100pct() -> None:
    """AC-15: none of the planted emails, phones, profile URLs or handles survive (100 postings)."""
    corpus = _corpus()
    assert len(corpus) >= 100
    survivors: list[str] = []
    for text, planted in corpus:
        cleaned = strip_pii(text).text
        survivors.extend(p for p in planted if p.lower() in cleaned.lower())
    assert survivors == []


def test_tokens_replace_pii_and_counts_recorded() -> None:
    """FR-15: replaced by neutral tokens; counts, never values, are reported."""
    result = strip_pii("Mail jane@example.com or call 020 7946 0958, see linkedin.com/in/jane")
    assert PII_TOKENS["email"] in result.text
    assert PII_TOKENS["phone"] in result.text
    assert PII_TOKENS["profile_url"] in result.text
    assert result.counts == {"email": 1, "phone": 1, "profile_url": 1}
    assert "jane" not in repr(result.counts)


@pytest.mark.parametrize(
    "text",
    [
        "Salary 50000 to 60000 per year, ref 123456",
        "Pay GBP 400-500 per day",
        "We are looking at example.com for hosting and available at https://acme.example/jobs",
        "Python 3.12, PyTorch 2.4 and TensorFlow; 5+ years; 2024-05-01",
        "Company profile https://www.linkedin.com/company/acme and https://github.com",
        "Visit box.com/pricing and index.com/x",
    ],
)
def test_no_false_positives_on_ordinary_text(text: str) -> None:
    """FR-15: ordinary posting text is left untouched."""
    assert strip_pii(text).text == text


def test_idempotent_on_corpus() -> None:
    """FR-15: stripping twice equals stripping once."""
    for text, _ in _corpus():
        once = strip_pii(text).text
        assert strip_pii(once).text == once


def test_no_network_or_http_imports() -> None:
    """NFR-2: the strip step is local; the module does not import network libraries."""
    source = open(strip_module.__file__, encoding="utf-8").read()  # noqa: SIM115
    assert not re.search(r"^\s*(import|from)\s+(socket|httpx|urllib|requests|http)\b", source, re.M)


def test_runs_with_sockets_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-15: no network call is made while stripping."""

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    assert strip_pii("jane@example.com").text == PII_TOKENS["email"]


@pytest.mark.parametrize(
    "hostile",
    [
        "a" * 300_000 + "[at]",
        "0 " * 100_000,
        "@" * 100_000,
        "x.com/" + "a" * 200_000,
        "[at] " * 50_000,
    ],
)
def test_size_bounded_work_on_hostile_input(hostile: str) -> None:
    """NFR-2: parsers stay fast on adversarial input (no catastrophic backtracking)."""
    start = time.perf_counter()
    strip_pii(hostile)
    assert time.perf_counter() - start < 5.0


_LOCAL = st.from_regex(r"[a-z][a-z0-9]{0,10}([._+-][a-z0-9]{1,6}){0,2}", fullmatch=True)
_DOMAIN = st.from_regex(r"[a-z][a-z0-9]{0,10}(\.[a-z]{2,6}){1,2}", fullmatch=True)
_FILLER = st.text(alphabet="abcdefg HIJK.,;\n", max_size=40)


@given(_FILLER, _LOCAL, _DOMAIN, _FILLER)
def test_any_email_is_removed(before: str, local: str, domain: str, after: str) -> None:
    """FR-15 property: an email embedded in arbitrary text never survives."""
    email = f"{local}@{domain}"
    cleaned = strip_pii(f"{before} {email} {after}").text
    assert email not in cleaned
    assert "@" not in cleaned


@given(_FILLER, _LOCAL, _DOMAIN, _FILLER)
def test_any_bracket_obfuscated_email_is_removed(
    before: str, local: str, domain: str, after: str
) -> None:
    """FR-15 property: '[at]' / '(dot)' obfuscated emails never survive."""
    obfuscated = f"{local} [at] " + domain.replace(".", " (dot) ")
    cleaned = strip_pii(f"{before} {obfuscated} {after}").text
    assert "[at]" not in cleaned.lower()
    assert "(dot)" not in cleaned.lower()


@given(
    st.sampled_from(["20", "121", "161", "1632", "7700", "7911", "800"]),
    st.from_regex(r"[0-9]{8}", fullmatch=True),
)
def test_any_uk_phone_is_removed(area: str, rest: str) -> None:
    """FR-15 property: UK numbers in 0, +44 and 0044 forms never survive."""
    national = (area + rest)[:10]
    for form in (f"0{national}", f"+44{national}", f"0044{national}", f"+44 (0){national}"):
        cleaned = strip_pii(f"call {form} now").text
        assert not re.search(r"\d{6}", cleaned), (form, cleaned)


@given(st.text(max_size=300))
def test_never_raises_and_is_idempotent(text: str) -> None:
    """FR-15 property: total on arbitrary unicode, and stable under re-application."""
    once = strip_pii(text).text
    assert strip_pii(once).text == once
