"""FR-18 (AC-18): fuzzy dedup with MinHash LSH; title excluded; parameters from configuration."""

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from odyssean.config.settings import DedupSettings, Settings
from odyssean.dedup.exact import fold_text
from odyssean.dedup.fuzzy import company_boilerplate, fuzzy_merges, shingles, signature
from odyssean.dedup.models import Candidate, MergeRule

T0 = datetime(2026, 12, 1, tzinfo=UTC)
PARAMS = DedupSettings()
BODY = (
    "You will design train and ship machine learning models that rank search results for "
    "millions of shoppers, working with data engineers and product managers in London."
)
OTHER_BODY = (
    "Our finance team needs an analyst to prepare monthly management accounts, reconcile "
    "ledgers and support the annual audit for the group's subsidiaries across the UK."
)


def _cand(job_id: str, title: str, body: str, company: str = "acme", days: int = 0) -> Candidate:
    return Candidate(job_id, company, title, "London", body, T0 + timedelta(days=days))


def test_defaults_match_the_spec() -> None:
    assert (PARAMS.num_perm, PARAMS.shingle_size, PARAMS.threshold) == (128, 4, 0.85)
    assert PARAMS.description_prefix_chars == 200


def test_parameters_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_DEDUP_THRESHOLD", "0.9")
    monkeypatch.setenv("ODYSSEAN_DEDUP_NUM_PERM", "64")
    dedup = Settings(_env_file=None).dedup
    assert (dedup.threshold, dedup.num_perm) == (0.9, 64)


def test_invalid_parameters_are_rejected() -> None:
    with pytest.raises(ValidationError):
        DedupSettings(threshold=1.5)
    with pytest.raises(ValidationError):
        DedupSettings(shingle_size=0)


def test_reworded_title_clusters() -> None:
    """AC-18: same company and body, reworded titles, one cluster with one canonical member."""
    merges = fuzzy_merges(
        [
            _cand("j_1", "Senior ML Engineer", BODY, days=0),
            _cand("j_2", "Senior Machine Learning Engineer - Search Ranking", BODY, days=1),
        ],
        PARAMS,
    )
    assert [(m.job_id, m.merged_into, m.rule) for m in merges] == [
        ("j_2", "j_1", MergeRule.MINHASH_LSH)
    ]
    assert merges[0].similarity >= PARAMS.threshold


def test_different_body_not_clustered() -> None:
    """AC-18: same company, different bodies, no merge."""
    cands = [_cand("j_1", "Engineer", BODY), _cand("j_2", "Engineer", OTHER_BODY)]
    assert fuzzy_merges(cands, PARAMS) == []


def test_title_is_not_part_of_the_shingles() -> None:
    """The shingle function has no title argument, and title words absent from the body stay out."""
    assert not any("reworded" in s for s in shingles("acme", BODY, PARAMS))


def test_same_text_from_another_company_is_not_merged() -> None:
    """FR-20: nothing merges across companies, whatever the similarity."""
    cands = [_cand("j_1", "ML", BODY, "acme"), _cand("j_2", "ML", BODY, "harnham")]
    assert fuzzy_merges(cands, PARAMS) == []


def test_only_the_description_prefix_counts() -> None:
    head = f"{BODY} {OTHER_BODY}"[:230]
    assert len(head) > PARAMS.description_prefix_chars
    a = _cand("j_1", "t", head + " Benefits include a pension and twenty five days of leave.")
    b = _cand("j_2", "t", head + " Apply by Friday for a first interview with our team.", days=1)
    assert len(fuzzy_merges([a, b], PARAMS)) == 1  # tails beyond 200 characters differ


def test_empty_descriptions_carry_no_signal() -> None:
    """Two postings with no body would otherwise match on the company name alone."""
    assert fuzzy_merges([_cand("j_1", "A", ""), _cand("j_2", "B", "")], PARAMS) == []


def test_result_is_independent_of_input_order() -> None:
    cands = [_cand(f"j_{i}", f"title {i}", BODY, days=i) for i in range(4)]
    assert fuzzy_merges(cands, PARAMS) == fuzzy_merges(cands[::-1], PARAMS)
    assert {m.merged_into for m in fuzzy_merges(cands, PARAMS)} == {"j_0"}


@given(st.text(max_size=300), st.text(max_size=40))
def test_shingles_never_raise_and_ignore_spacing(body: str, company: str) -> None:
    spaced = body.replace(" ", "   ")
    assert shingles(company, body, PARAMS) == shingles(company, spaced, PARAMS)


def test_signature_equals_the_one_shingle_at_a_time_minhash() -> None:
    """The batched MinHash is the same signature as updating shingle by shingle."""
    from datasketch import MinHash

    cand = _cand("a", "ML Engineer", BODY)
    mh = signature(cand, PARAMS)
    assert mh is not None
    reference = MinHash(num_perm=PARAMS.num_perm)
    for gram in sorted(shingles(cand.company_norm, cand.description_text, PARAMS)):
        reference.update(gram.encode("utf-8"))
    assert list(mh.hashvalues) == list(reference.hashvalues)


def test_precomputed_words_give_the_same_shingles_and_boilerplate() -> None:
    cands = [_cand(str(n), f"Role {n}", f"{OTHER_BODY} {BODY}") for n in range(6)]
    words = {c.job_id: fold_text(c.description_text).split() for c in cands}
    assert company_boilerplate(cands, PARAMS, words) == company_boilerplate(cands, PARAMS)
    assert shingles("acme", cands[0].description_text, PARAMS, words=words["0"]) == shingles(
        "acme", cands[0].description_text, PARAMS
    )
