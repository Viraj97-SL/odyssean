"""FR-23, T-48 (A37): confirmation rules need an ATS-specific path AND text on an allowed page."""

from datetime import UTC, datetime

import pytest

from odyssean.apply.adapters.confirmation import collect_evidence, normalise_text, text_hash
from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist

NOW = datetime(2026, 12, 12, tzinfo=UTC)
CASES = {
    "greenhouse": (
        "https://boards.greenhouse.io/acme/jobs/123/confirmation",
        "Thank you for applying.",
    ),
    "lever": ("https://jobs.lever.co/acme/thanks", "Application submitted!"),
    "ashby": (
        "https://jobs.ashbyhq.com/acme/confirmation",
        "Your application was successfully submitted.",
    ),
}
ALLOW = Allowlist(["boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com"])


def _adapter(name: str):  # type: ignore[no-untyped-def]
    found = default_registry().get(name)
    assert found is not None
    return found


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_adapter_matches_its_own_confirmation_page(name: str) -> None:
    url, text = CASES[name]
    evidence = collect_evidence(_adapter(name).confirmation_rules, ALLOW, url, text, NOW)
    assert evidence is not None
    assert evidence.rule_id == f"{name}:confirmation_page"
    assert evidence.text_hash == text_hash(text)
    assert evidence.observed_at == NOW


@pytest.mark.parametrize("name", sorted(CASES))
def test_text_alone_or_path_alone_is_not_evidence(name: str) -> None:
    """T-48: a generic thank-you on the wrong page, or a right path without the text."""
    url, text = CASES[name]
    rules = _adapter(name).confirmation_rules
    other = url.rsplit("/", 1)[0] + "/apply"
    assert collect_evidence(rules, ALLOW, other, text, NOW) is None
    assert collect_evidence(rules, ALLOW, url, "Welcome. Fill in the form below.", NOW) is None


@pytest.mark.parametrize("name", sorted(CASES))
def test_error_wording_on_a_matching_page_is_not_evidence(name: str) -> None:
    url, text = CASES[name]
    page = f"{text} There were problems with your submission. Required: email"
    assert collect_evidence(_adapter(name).confirmation_rules, ALLOW, url, page, NOW) is None


def test_off_allowlist_page_is_never_evidence() -> None:
    url, text = CASES["lever"]
    lookalike = url.replace("jobs.lever.co", "jobs.lever.co.evil.example")
    assert (
        collect_evidence(_adapter("lever").confirmation_rules, ALLOW, lookalike, text, NOW) is None
    )


def test_stored_url_drops_query_and_fragment() -> None:
    url, text = CASES["greenhouse"]
    evidence = collect_evidence(
        _adapter("greenhouse").confirmation_rules, ALLOW, f"{url}?token=secret#x", text, NOW
    )
    assert evidence is not None
    assert evidence.url == url


def test_text_hash_ignores_case_spacing_and_zero_width() -> None:
    assert text_hash("Thank  you\nfor APPLYING") == text_hash("thank you for\u200b applying")
    assert normalise_text("A\u200bB") == "ab"
