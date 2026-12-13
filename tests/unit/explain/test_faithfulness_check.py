"""FR-25 (AC-25), C60: every claim must resolve to stored text and known ESCO IDs, or be dropped."""

from explain_helpers import DESCRIPTION, PYTORCH, SPARK, make_job, make_view

from odyssean.domain.job import Skill
from odyssean.explain.explanation import Alignment, Claim, Explanation, find_span
from odyssean.explain.faithfulness import check_faithfulness
from odyssean.explain.gaps import UNLINKED, Gap
from odyssean.profile.models import SourceSpan

CV_TEXT = "Built PyTorch models for ranking. Contact: Jane Q Placeholder."
FAKE_ESCO = "http://data.europa.eu/esco/skill/not-in-the-job"


def _good_claim() -> Claim:
    return Claim(
        text="PyTorch is in your CV and in the posting",
        esco_uri=PYTORCH,
        cv_evidence=find_span(CV_TEXT, "PyTorch"),
        job_evidence=find_span(DESCRIPTION, "PyTorch"),
    )


def _check(claims: list[Claim], gaps: list[Gap] | None = None, forbidden: tuple[str, ...] = ()):  # type: ignore[no-untyped-def]
    explanation = Explanation(
        matched_skills=claims,
        alignment=[Alignment(dimension="salary", status="aligned", detail="ok")],
        applied_filters=["seniority"],
    )
    return check_faithfulness(
        explanation,
        gaps or [],
        job=make_job(),
        cv_text=CV_TEXT,
        view=make_view((("PyTorch", PYTORCH),)),
        forbidden=forbidden,
    )


def test_good_claims_pass_untouched() -> None:
    result = _check([_good_claim()])
    assert result.dropped == 0
    assert result.explanation.matched_skills == [_good_claim()]
    assert result.explanation.alignment
    assert result.explanation.applied_filters == ["seniority"]


def test_two_bad_claims_dropped_count_2() -> None:
    """AC-25: a CV span that does not exist and an ESCO ID not in the job are both dropped."""
    bad_span = _good_claim().model_copy(
        update={"cv_evidence": SourceSpan(start=500, end=510, quote="PyTorch")}
    )
    bad_esco = _good_claim().model_copy(update={"esco_uri": FAKE_ESCO})
    result = _check([_good_claim(), bad_span, bad_esco])
    assert result.explanation.matched_skills == [_good_claim()]
    assert result.dropped == 2


def test_quote_must_match_the_text_at_the_offsets() -> None:
    wrong = _good_claim().model_copy(
        update={"job_evidence": SourceSpan(start=3, end=10, quote="PyTorch")}
    )
    assert _check([wrong]).dropped == 1


def test_gap_with_unknown_esco_or_bad_span_is_dropped_and_unlinked_is_kept() -> None:
    ok = Gap(
        label="Spark",
        esco_id=SPARK,
        severity="essential",
        job_evidence=find_span(DESCRIPTION, "Spark"),
        text="Spark: not evidenced in your CV",
    )
    unlinked = ok.model_copy(update={"esco_id": UNLINKED})
    foreign = ok.model_copy(update={"esco_id": FAKE_ESCO})
    off = ok.model_copy(update={"job_evidence": SourceSpan(start=900, end=905, quote="Spark")})
    result = _check([], [ok, unlinked, foreign, off])
    assert result.gaps == [ok, unlinked]
    assert result.dropped == 2


def test_redacted_identifier_in_a_claim_is_dropped() -> None:
    """AC-25: a planted name never appears in a shown explanation."""
    leaky = _good_claim().model_copy(update={"text": "Jane Q Placeholder knows PyTorch"})
    result = _check([leaky, _good_claim()], forbidden=("jane q placeholder",))
    assert result.explanation.matched_skills == [_good_claim()]
    assert result.dropped == 1


def test_matched_claim_must_be_a_skill_of_the_cv_view() -> None:
    other = Skill(label="SQL", esco_uri="http://data.europa.eu/esco/skill/sql")
    claim = Claim(text="SQL is in your CV and in the posting", esco_uri=other.esco_uri)
    assert _check([claim]).dropped == 1
