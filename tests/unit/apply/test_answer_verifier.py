"""FR-17 (AC-17), T-42: the rule-based verifier is a fail-closed floor."""

import string

from hypothesis import given
from hypothesis import strategies as st

from atalanta.apply.answers.context import AnswerContext, ContextSnippet
from atalanta.apply.answers.verify import COMMON_WORDS, unsupported_claims, verify_answer
from atalanta.apply.models import ProfileFieldCitation, ProposedAnswer

CONTEXT = AnswerContext(
    (
        ContextSnippet(
            "role:0",
            "ML Engineer at Northwind (2021-03 to present). Shipped a ranker in Python "
            "that cut latency by 30%.",
        ),
        ContextSnippet("skill:Python", "Python"),
        ContextSnippet("skill:Rust", "Rust"),
        ContextSnippet("summary", "Builds retrieval systems."),
    ),
    "",
)


def _answer(
    value: str | None, *refs: str, abstain: bool = False, reason: str | None = None
) -> ProposedAnswer:
    cites = [ProfileFieldCitation(field_id=r) for r in refs]
    return ProposedAnswer(
        value=value, citations=cites, confidence=0.8, abstain=abstain, reason=reason
    )


def test_cited_restatement_is_ready_with_resolvable_citations() -> None:
    """AC-17 (a)."""
    plan = verify_answer(
        "q1",
        _answer("I shipped a ranker in Python at Northwind that cut latency by 30%.", "role:0"),
        CONTEXT,
    )
    assert plan.status == "ready"
    assert plan.origin == "llm_answer"
    assert plan.citations == [ProfileFieldCitation(field_id="role:0")]
    resolved = CONTEXT.resolve("role:0")
    assert resolved is not None
    assert "Northwind" in resolved.text


def test_uncited_skill_and_number_claim_needs_user() -> None:
    """AC-17 (b): "8 years of Rust" cited to a span that never mentions Rust or 8."""
    plan = verify_answer("q1", _answer("I have 8 years of Rust.", "summary"), CONTEXT)
    assert plan.status == "needs_user"
    assert plan.value is None
    assert plan.reason is not None
    assert "unsupported claim" in plan.reason


def test_lowercase_known_skill_not_in_cited_span_is_caught() -> None:
    plan = verify_answer("q1", _answer("I enjoy building things in rust.", "summary"), CONTEXT)
    assert plan.status == "needs_user"


def test_no_citation_and_unresolved_citation() -> None:
    """AC-17 (c)."""
    none = verify_answer("q1", _answer("I build retrieval systems."), CONTEXT)
    assert none.reason == "missing citation"
    bad = verify_answer("q1", _answer("I build retrieval systems.", "role:9"), CONTEXT)
    assert bad.reason is not None
    assert bad.reason.startswith("citation does not resolve")


def test_abstain_and_empty_need_user() -> None:
    """AC-17 (d)."""
    plan = verify_answer("q1", _answer(None, abstain=True, reason="no evidence"), CONTEXT)
    assert plan.status == "needs_user"
    assert plan.reason == "abstained: no evidence"
    assert verify_answer("q1", _answer("  ", "summary"), CONTEXT).reason == "empty answer"


def test_over_length_is_sent_back_not_truncated() -> None:
    """AC-17 (e)."""
    plan = verify_answer(
        "q1", _answer("Builds retrieval systems. " * 5, "summary"), CONTEXT, max_chars=50
    )
    assert plan.status == "needs_user"
    assert plan.value is None
    assert plan.reason is not None
    assert plan.reason.startswith("over length")


def test_dates_and_months_must_be_cited() -> None:
    cited = "Worked at Northwind from March 2021."
    assert unsupported_claims("I joined Northwind in March 2021.", cited) == []
    assert unsupported_claims("I joined Northwind in March 2019.", cited) == ["2019"]


def test_month_name_is_a_claim_too() -> None:
    """A date is a claim: a month the cited span does not contain is caught."""
    assert unsupported_claims("I started in August.", "Worked at Northwind.") == ["August"]
    assert unsupported_claims("I started in March.", "Worked from March 2021.") == []


def test_employer_not_in_cited_span_is_caught() -> None:
    assert unsupported_claims("I worked at Globex.", "Worked at Northwind.") == ["Globex"]


def test_metric_formats_normalised() -> None:
    assert unsupported_claims("Latency fell by 30%.", "cut latency by 30%") == []
    assert unsupported_claims("Latency fell by 35%.", "cut latency by 30%") == ["35%"]


_ENTITY = (
    st.text(alphabet=string.ascii_lowercase, min_size=6, max_size=12)
    .map(str.capitalize)
    .filter(lambda w: w.casefold() not in COMMON_WORDS)
)


@given(entity=_ENTITY)
def test_invented_entity_never_ready(entity: str) -> None:
    """T-42: a capitalised name absent from the cited span is always caught."""
    answer = _answer(f"I led a team at {entity} on a project.", "summary")
    plan = verify_answer("q1", answer, CONTEXT)
    assert plan.status == "needs_user"
    assert entity.casefold() in (plan.reason or "").casefold()


@given(number=st.integers(min_value=2, max_value=10_000))
def test_invented_number_never_ready(number: int) -> None:
    plan = verify_answer("q1", _answer(f"I managed {number} engineers.", "summary"), CONTEXT)
    assert plan.status == "needs_user"
