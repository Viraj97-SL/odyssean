"""FR-21 (AC-21): rule-based role-family classifier with an `other` fallback."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.domain.job import RoleFamily
from odyssean.enrich.role_family import RoleFamilyMatch, classify_role_family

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
    # SPEC-006 FR-20: IT families. The first six were `other` under SPEC-001 FR-21; the spec
    # changed, so their expected family changed with it.
    ("Backend Software Engineer", R.BACKEND_ENGINEER),
    ("Product Manager - AI Products", R.TECHNICAL_MANAGER),
    ("Solutions Architect", R.SOLUTIONS_ARCHITECT),
    ("Frontend Developer", R.FRONTEND_ENGINEER),
    ("DevOps Engineer", R.DEVOPS_SRE),
    ("QA Engineer", R.QA_TEST_ENGINEER),
    ("Software Engineer", R.SOFTWARE_ENGINEER),
    ("Senior Software Developer", R.SOFTWARE_ENGINEER),
    ("Member of Technical Staff", R.SOFTWARE_ENGINEER),
    ("Full Stack Developer", R.BACKEND_ENGINEER),
    ("Python Developer", R.BACKEND_ENGINEER),
    ("React Developer", R.FRONTEND_ENGINEER),
    ("Front-End Engineer", R.FRONTEND_ENGINEER),
    ("iOS Developer", R.MOBILE_ENGINEER),
    ("Android Engineer", R.MOBILE_ENGINEER),
    ("Site Reliability Engineer", R.DEVOPS_SRE),
    ("Platform Engineer", R.DEVOPS_SRE),
    ("Cloud Engineer", R.CLOUD_INFRASTRUCTURE),
    ("AWS Architect", R.CLOUD_INFRASTRUCTURE),
    ("Infrastructure Engineer", R.CLOUD_INFRASTRUCTURE),
    ("Network Engineer", R.NETWORK_ENGINEER),
    ("NOC Technician", R.NETWORK_ENGINEER),
    ("Cyber Security Analyst", R.SECURITY_ENGINEER),
    ("Security Engineer", R.SECURITY_ENGINEER),
    ("Penetration Tester", R.SECURITY_ENGINEER),
    ("Test Automation Engineer", R.QA_TEST_ENGINEER),
    ("Software Tester", R.QA_TEST_ENGINEER),
    ("IT Support Technician", R.IT_SUPPORT),
    ("Service Desk Analyst", R.IT_SUPPORT),
    ("IT Technician", R.IT_SUPPORT),
    ("Systems Administrator", R.SYSTEMS_ADMINISTRATOR),
    ("Linux Administrator", R.SYSTEMS_ADMINISTRATOR),
    ("Database Administrator", R.DATABASE_ADMINISTRATOR),
    ("SQL Developer", R.DATABASE_ADMINISTRATOR),
    ("Enterprise Architect", R.SOLUTIONS_ARCHITECT),
    ("Engineering Manager", R.TECHNICAL_MANAGER),
    ("Scrum Master", R.TECHNICAL_MANAGER),
    ("UX Designer", R.UX_UI_DESIGNER),
    ("Product Designer", R.UX_UI_DESIGNER),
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
    # SPEC-006 FR-20: "Product Manager" is now a family of its own; the point of this check is
    # unchanged, the description still does not decide a non-generic title.
    assert classify_role_family("Product Manager", description).family == R.TECHNICAL_MANAGER


def test_description_fallback_reads_only_the_opening() -> None:
    """FR-21: a late mention in a long description is not a signal."""
    padding = "We value teamwork and curiosity. " * 40
    late = classify_role_family("Engineer II", padding + "machine learning engineer")
    assert late.family == R.OTHER
    # SPEC-006 FR-20: a "Software Engineer" title is classified from the title alone.
    titled = classify_role_family("Software Engineer", padding + "machine learning engineer")
    assert titled == RoleFamilyMatch(R.SOFTWARE_ENGINEER, "software_engineer", "title")


def test_it_rules_never_take_a_title_the_ai_ml_rules_classify() -> None:
    """SPEC-006 AC-15 (FR-21): AI/ML rules run first, so those titles keep their family."""
    from odyssean.domain.job import AI_ML_ROLE_FAMILIES

    for title, family in LABELLED:
        if family in AI_ML_ROLE_FAMILIES:
            assert classify_role_family(title).family == family, title
    assert classify_role_family("Machine Learning Software Engineer").family == R.ML_ENGINEER
    assert classify_role_family("Data Platform Engineer").family == R.DATA_ENGINEER
    assert classify_role_family("ML Platform Engineer").family == R.MLOPS
    assert classify_role_family("Senior AI Software Engineer").family == R.AI_ENGINEER
    # The AI/ML description fallback still wins over an IT title rule, as it did before.
    opening = "You will build and deploy models as a machine learning engineer on our team."
    kept = classify_role_family("Software Engineer", opening)
    assert kept == RoleFamilyMatch(R.ML_ENGINEER, "ml_engineer", "description")
    # A generic title with an IT opening is classified from that opening.
    it_opening = "We are hiring a site reliability engineer to run our platform."
    assert classify_role_family("Engineer II", it_opening).family == R.DEVOPS_SRE


def test_it_families_read_as_other_in_the_ai_ml_taxonomy() -> None:
    """SPEC-006 AC-15: the frozen label sets keep seeing the eight-value taxonomy."""
    from odyssean.domain.job import AI_ML_ROLE_FAMILIES, to_ai_ml_taxonomy

    for family in RoleFamily:
        collapsed = to_ai_ml_taxonomy(family)
        assert collapsed == (family if family in AI_ML_ROLE_FAMILIES else R.OTHER)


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
