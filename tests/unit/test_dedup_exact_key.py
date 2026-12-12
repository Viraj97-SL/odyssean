"""FR-17 (AC-17): the stable exact-dedup key and exact merges."""

from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from atalanta.dedup.exact import exact_merges, stable_key
from atalanta.dedup.models import Candidate, MergeRule

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _cand(job_id: str, days: int = 0, **overrides: str) -> Candidate:
    fields = {
        "company_norm": "acme",
        "title": "ML Engineer",
        "location_raw": "London",
        "description_text": "body",
        **overrides,
    }
    return Candidate(job_id=job_id, first_seen_at=T0 + timedelta(days=days), **fields)


def test_key_ignores_case_spacing_and_punctuation() -> None:
    assert stable_key("acme", "ML  Engineer", "London, UK") == stable_key(
        "acme", "ml engineer!", "london uk"
    )


def test_key_differs_by_company_title_or_location() -> None:
    base = stable_key("acme", "ml engineer", "london")
    assert stable_key("beta", "ml engineer", "london") != base
    assert stable_key("acme", "data scientist", "london") != base
    assert stable_key("acme", "ml engineer", "leeds") != base


@given(st.text(min_size=1), st.text(), st.text())
def test_key_ignores_edge_whitespace(company: str, title: str, loc: str) -> None:
    assert stable_key(company, title, loc) == stable_key(company, f"  {title}\t", f"{loc} \n")


def test_earliest_posting_is_the_canonical_one() -> None:
    merges = exact_merges([_cand("j_b", 2), _cand("j_a", 1), _cand("j_c", 3, company_norm="beta")])
    assert [(m.job_id, m.merged_into, m.rule, m.similarity) for m in merges] == [
        ("j_b", "j_a", MergeRule.EXACT_KEY, 1.0)
    ]


def test_merge_choice_does_not_depend_on_input_order() -> None:
    cands = [_cand("j_a", 1), _cand("j_b", 1), _cand("j_c", 1)]
    assert exact_merges(cands) == exact_merges(list(reversed(cands)))
