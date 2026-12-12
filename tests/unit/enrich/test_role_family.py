"""FR-21 (AC-21): rule-based role-family classifier with an `other` fallback."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from atalanta.domain.job import RoleFamily
from atalanta.enrich.role_family import RoleFamilyMatch, classify_role_family

R = RoleFamily
# Ported from the v0.x labelled set (taxonomy widened: CV and NLP titles fold into ml_engineer
# or data_scientist, "analyst" and "mlops" are first-class), then extended.
LABELLED: list[tuple[str, RoleFamily]] = [
    ("MLOps Engineer", R.MLOPS),
    ("Senior MLOps Engineer", R.MLOPS),
    ("ML Platform Engineer", R.MLOPS),
    ("Machine Learning Infrastructure Engineer", R.MLOPS),
    ("Machine Learning Operations Engineer", R.MLOPS),
    ("LLMOps Engineer", R.MLOPS),
    ("Engineering Manager, ML Platform", R.MLOPS),
    ("Computer Vision Engineer", R.ML_ENGINEER),
    ("Senior Computer Vision Engineer - Autonomous Driving", R.ML_ENGINEER),
    ("CV Engineer (Image Recognition)", R.ML_ENGINEER),
    ("NLP Engineer", R.ML_ENGINEER),
    ("Senior NLP Engineer - Chatbots", R.ML_ENGINEER),
    ("Deep Learning Engineer", R.ML_ENGINEER),
    ("Speech Recognition Engineer", R.ML_ENGINEER),
    ("Machine Learning Engineer", R.ML_ENGINEER),
    ("Senior Machine Learning Engineer", R.ML_ENGINEER),
    ("ML Engineer", R.ML_ENGINEER),
    ("Staff ML Engineer", R.ML_ENGINEER),
    ("Machine Learning Engineer - Content Intelligence", R.ML_ENGINEER),
    ("Machine Learning Software Engineer", R.ML_ENGINEER),
    ("Machine Learning Engineering Manager", R.ML_ENGINEER),
    ("Head of Machine Learning", R.ML_ENGINEER),
    ("Reinforcement Learning Engineer", R.ML_ENGINEER),
    ("AI Engineer", R.AI_ENGINEER),
    ("Senior AI Engineer", R.AI_ENGINEER),
    ("LLM Engineer", R.AI_ENGINEER),
    ("Generative AI Engineer", R.AI_ENGINEER),
    ("GenAI Solutions Engineer", R.AI_ENGINEER),
    ("Prompt Engineer", R.AI_ENGINEER),
    ("AI/ML Engineer", R.AI_ENGINEER),
    ("Artificial Intelligence Engineer", R.AI_ENGINEER),
    ("Applied AI Engineer", R.AI_ENGINEER),
    ("Senior AI Software Engineer", R.AI_ENGINEER),
    ("Head of AI", R.AI_ENGINEER),
    ("Research Scientist - Reinforcement Learning", R.RESEARCH),
    ("Research Engineer, Foundation Models", R.RESEARCH),
    ("Applied Scientist", R.RESEARCH),
    ("AI Research Scientist", R.RESEARCH),
    ("Machine Learning Researcher", R.RESEARCH),
    ("Research Associate (Machine Learning)", R.RESEARCH),
    ("Data Scientist", R.DATA_SCIENTIST),
    ("Senior Data Scientist", R.DATA_SCIENTIST),
    ("Lead Data Scientist - Pricing", R.DATA_SCIENTIST),
    ("Data Scientist (NLP)", R.DATA_SCIENTIST),
    ("Natural Language Processing Scientist", R.DATA_SCIENTIST),
    ("Machine Learning Scientist", R.DATA_SCIENTIST),
    ("Head of Data Science", R.DATA_SCIENTIST),
    ("Data Science Manager", R.DATA_SCIENTIST),
    ("Decision Scientist", R.DATA_SCIENTIST),
    ("Data Engineer", R.DATA_ENGINEER),
    ("Senior Data Engineer", R.DATA_ENGINEER),
    ("Data Engineer - Analytics Platform", R.DATA_ENGINEER),
    ("Principal Data Engineer", R.DATA_ENGINEER),
    ("Analytics Engineer", R.DATA_ENGINEER),
    ("Big Data Engineer", R.DATA_ENGINEER),
    ("Data Platform Engineer", R.DATA_ENGINEER),
    ("ETL Developer", R.DATA_ENGINEER),
    ("Data Engineering Manager", R.DATA_ENGINEER),
    ("Data Analyst", R.ANALYST),
    ("Senior Data Analyst", R.ANALYST),
    ("Business Intelligence Analyst", R.ANALYST),
    ("BI Developer", R.ANALYST),
    ("Product Analyst", R.ANALYST),
    ("Insights Analyst", R.ANALYST),
    ("Backend Software Engineer", R.OTHER),
    ("Product Manager - AI Products", R.OTHER),
    ("Solutions Architect", R.OTHER),
    ("Frontend Developer", R.OTHER),
    ("DevOps Engineer", R.OTHER),
    ("QA Engineer", R.OTHER),
    ("Business Analyst", R.OTHER),
    ("Office Manager", R.OTHER),
    ("Account Executive, AI Platform", R.OTHER),
    ("Recruiter - Machine Learning", R.OTHER),
    ("Engineer II", R.OTHER),
]


@pytest.mark.parametrize(("title", "expected"), LABELLED)
def test_labelled_titles(title: str, expected: RoleFamily) -> None:
    """AC-21: each labelled title maps to its family."""
    assert classify_role_family(title).family == expected


def test_ac21_examples() -> None:
    """AC-21: 'Senior Machine Learning Engineer' is ml_engineer, 'Office Manager' is other."""
    assert classify_role_family("Senior Machine Learning Engineer").family == R.ML_ENGINEER
    assert classify_role_family("Office Manager").family == R.OTHER


def test_every_family_is_reachable() -> None:
    """FR-21: the taxonomy has no dead values."""
    assert {family for _, family in LABELLED} == set(RoleFamily)


def test_mlops_beats_generic_ml_engineer() -> None:
    """FR-21: specific rules run first."""
    assert classify_role_family("MLOps Engineer").family == R.MLOPS


def test_match_reports_rule_and_source_for_provenance() -> None:
    """FR-27: the winning rule and where it matched are available for provenance."""
    match = classify_role_family("Senior Data Scientist")
    assert match == RoleFamilyMatch(R.DATA_SCIENTIST, "data_scientist", "title")
    assert classify_role_family("Office Manager") == RoleFamilyMatch(R.OTHER, None, "none")


def test_description_fallback_only_for_generic_technical_titles() -> None:
    """FR-21: description is used only when the title is a generic technical title."""
    description = "You will build and deploy models as a machine learning engineer on our team."
    generic = classify_role_family("Engineer II", description)
    assert generic == RoleFamilyMatch(R.ML_ENGINEER, "ml_engineer", "description")
    assert classify_role_family("Office Manager", description).family == R.OTHER
    assert classify_role_family("Product Manager", description).family == R.OTHER


def test_description_fallback_reads_only_the_opening() -> None:
    """FR-21: a late mention in a long description is not a signal."""
    padding = "We value teamwork and curiosity. " * 40
    late = classify_role_family("Software Engineer", padding + "machine learning engineer")
    assert late.family == R.OTHER


def test_no_signal_is_other_not_a_guess() -> None:
    """FR-21: `other` when nothing matches, including empty input."""
    assert classify_role_family("").family == R.OTHER
    assert classify_role_family("   ").family == R.OTHER
    assert classify_role_family("Barista").family == R.OTHER


@given(
    st.sampled_from([title for title, _ in LABELLED]),
    st.sampled_from(["Senior", "Junior", "Lead", "Principal", "Staff"]),
)
def test_seniority_prefix_does_not_change_family(title: str, prefix: str) -> None:
    """FR-21 property: a seniority word in front never changes the family."""
    assert classify_role_family(f"{prefix} {title}").family == classify_role_family(title).family


@given(st.sampled_from([title for title, _ in LABELLED]))
def test_case_and_spacing_do_not_matter(title: str) -> None:
    """FR-21 property: classification is case- and whitespace-insensitive."""
    messy = "  " + title.upper().replace(" ", "   ") + " \t"
    assert classify_role_family(messy).family == classify_role_family(title).family


@given(st.text(max_size=200), st.one_of(st.none(), st.text(max_size=400)))
def test_total_on_arbitrary_input(title: str, description: str | None) -> None:
    """FR-21 property: never raises and always returns a taxonomy value."""
    assert classify_role_family(title, description).family in set(RoleFamily)
