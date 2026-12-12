"""FR-15 (AC-15, NFR-2): deterministic PII strip A (emails, phones, profile URLs, handles).

Recruiter and poster names are strip B (T22) and are not covered here.
"""

import re
import socket
import time
from datetime import UTC, datetime
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from atalanta.domain.raw import RawPosting
from atalanta.pii import names as names_module
from atalanta.pii import strip as strip_module
from atalanta.pii.names import strip_names, strip_payload
from atalanta.pii.posting import strip_raw_posting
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


# ---------------------------------------------------------------------------------------------
# Strip B (T22): recruiter and poster names, by field and by pattern
# ---------------------------------------------------------------------------------------------

_NAME_PATTERNS = [
    # (posting text, names that must be gone)
    ("Contact: Jane Doe for details", ["Jane Doe"]),
    ("Please contact Priya Raman-Smith on the number below", ["Priya Raman-Smith"]),
    ("Recruiter: Tom O'Neill, Senior Consultant", ["Tom O'Neill"]),
    ("Hiring manager - Aisha Khan", ["Aisha Khan"]),
    ("Posted by Wei Zhang", ["Wei Zhang"]),
    ("Ask for Marcus van der Berg", ["Marcus van der Berg"]),
    ("Reach out to Sofia Garcia directly", ["Sofia Garcia"]),
    ("Speak to Daniel Okafor about the role", ["Daniel Okafor"]),
    ("Apply to Chloe Evans", ["Chloe Evans"]),
    ("Great role.\n\nKind regards,\nJane Doe\nTalent Partner", ["Jane Doe"]),
    ("Great role.\nThanks,\nOmar Haddad", ["Omar Haddad"]),
    ("Great role. Best regards, Lena Fischer", ["Lena Fischer"]),
    ("<p>Contact: <b>Jane Doe</b></p>", ["Jane Doe"]),
]


@pytest.mark.parametrize(("text", "names"), _NAME_PATTERNS)
def test_name_patterns_removed(text: str, names: list[str]) -> None:
    """FR-15 (AC-15): recruiter names introduced by contact cues or signatures are removed."""
    cleaned = strip_names(text).text
    assert all(name not in cleaned for name in names), cleaned
    assert PII_TOKENS["name"] in cleaned


@pytest.mark.parametrize(
    "text",
    [
        "Contact Us for more information",
        "Please contact the recruitment team",
        "Contact: HR Team",
        "Speak to your manager",
        "Reach out to our Careers team",
        "Thanks, we will be in touch",
        "Best of luck with your application",
        "Hiring manager: Head of AI and Data",
        "We use PyTorch and LangChain at Jane Street Capital",
    ],
)
def test_names_no_false_positives(text: str) -> None:
    """FR-15: ordinary phrases that merely resemble contact cues are left alone."""
    assert strip_names(text).text == text


def test_known_names_removed_everywhere_in_text() -> None:
    """FR-15: a name found in a contact field is removed from the description body too."""
    text = "Jane Doe leads the team. Questions about the role? jane doe will answer."
    result = strip_names(text, known_names=["Jane Doe"])
    assert "doe" not in result.text.lower()
    assert result.counts == {"name": 2}


def test_known_name_tokens_protected_by_company_name() -> None:
    """FR-15: a recruiter named 'Jane' does not erase the company 'Jane Street'."""
    text = "Jane Street is hiring. Jane Doe will call you."
    result = strip_names(text, known_names=["Jane Doe"], protected=["Jane Street"])
    assert "Jane Street" in result.text
    assert "Doe" not in result.text


_FIELD_POSTING = {
    "id": 7,
    "recruiter": "Jane Doe",
    "contact": {"name": "Tom Brown", "email": "tom@agency.example", "phone": "020 7946 0958"},
    "hiring_manager_name": "Aisha Khan",
    "by": "throwaway123",
    "location": "London",
    "descriptionPlain": "Role overview. Aisha Khan manages the team. Email tom@agency.example.",
    "nested": {"notes": ["Call Jane Doe", "Remote friendly"]},
}


def test_contact_fields_redacted_and_text_leaves_cleaned() -> None:
    """FR-15 (AC-15): contact fields are replaced; names found there vanish from other leaves."""
    cleaned, names, counts = strip_payload(_FIELD_POSTING)
    flat = repr(cleaned)
    for planted in (
        "Jane Doe",
        "Tom Brown",
        "Aisha Khan",
        "agency.example",
        "7946",
        "throwaway123",
    ):
        assert planted not in flat, planted
    assert cleaned["id"] == 7
    assert cleaned["location"] == "London"
    assert "Remote friendly" in cleaned["nested"]["notes"]
    assert {"Jane Doe", "Tom Brown", "Aisha Khan"} <= set(names)
    assert counts.get("name", 0) >= 4
    assert _FIELD_POSTING["recruiter"] == "Jane Doe"  # input is not mutated


def _posting(**overrides: object) -> RawPosting:
    fields: dict[str, Any] = {
        "source": "hn",
        "source_job_id": "1",
        "fetched_at": datetime(2026, 12, 12, tzinfo=UTC),
        "title": "ML Engineer",
        "company_name": "Jane Street",
        "description": "Contact: Jane Doe, jane@example.com, 07700 900123",
        "payload": {"recruiter": "Jane Doe", "company": "Jane Street"},
    }
    fields.update(overrides)
    return RawPosting(**fields)


def test_company_name_untouched() -> None:
    """FR-15: `company_name` is never modified, even if it looks like a person or an email."""
    for company in ("Jane Street", "Doe & Sons Ltd", "Jane Doe Consulting", "hello@acme.example"):
        posting = _posting(company_name=company)
        cleaned = strip_raw_posting(posting).posting
        assert cleaned.company_name == company


def test_raw_posting_fully_stripped() -> None:
    """FR-15 (AC-15): every free-text field and the payload of a posting are stripped."""
    result = strip_raw_posting(_posting(title="ML Engineer, contact Jane Doe"))
    dumped = result.posting.model_dump_json()
    for planted in ("Jane Doe", "jane@example.com", "900123"):
        assert planted not in dumped, planted
    assert result.counts["email"] >= 1
    assert result.counts["name"] >= 1


def test_strip_b_makes_no_network_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-15: strip B is local, like strip A."""

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    assert PII_TOKENS["name"] in strip_names("Contact: Jane Doe").text
    source = open(names_module.__file__, encoding="utf-8").read()  # noqa: SIM115
    assert not re.search(r"^\s*(import|from)\s+(socket|httpx|urllib|requests|http)\b", source, re.M)


@pytest.mark.parametrize(
    "hostile",
    [
        "Contact: " + "Aa " * 100_000,
        "Contact" + " " * 100_000 + "Jane",
        "Thanks,\n" * 50_000,
        "Contact: " + "A" * 300_000,
    ],
)
def test_names_size_bounded_work(hostile: str) -> None:
    """NFR-2: strip B stays fast on adversarial input."""
    start = time.perf_counter()
    strip_names(hostile, known_names=["Jane Doe"])
    assert time.perf_counter() - start < 5.0


@given(st.text(max_size=300))
def test_names_total_and_idempotent(text: str) -> None:
    """FR-15 property: strip B never raises and is stable under re-application."""
    once = strip_names(text).text
    assert strip_names(once).text == once
