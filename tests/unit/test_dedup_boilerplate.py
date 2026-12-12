"""FR-18 / AC-18 regression: shared boilerplate must not merge different roles (dedup over-merge).

Real runs merged hundreds of distinct postings of one employer because every posting opened with
the same company introduction, and the 200-character window saw nothing else. All text is
synthetic.
"""

from datetime import UTC, datetime, timedelta

from odyssean.config.settings import DedupSettings
from odyssean.dedup.fuzzy import fuzzy_merges, location_compatible, title_compatible
from odyssean.dedup.models import Candidate

T0 = datetime(2026, 12, 1, tzinfo=UTC)
PARAMS = DedupSettings()
INTRO = (
    "Why Zorbex. At Zorbex we are transforming how widget logistics operates. By combining "
    "frontier automation with deep domain expertise we build tools used by thousands of "
    "operators every day, and we are growing quickly across several continents. "
)
ROLES = [
    (
        "Account Executive, Enterprise",
        "You will own a quota selling subscriptions to large retailers.",
    ),
    ("Platform Engineer", "You will run kubernetes clusters and improve our deployment pipeline."),
    ("People Advisor", "You will advise managers on hiring, onboarding and performance reviews."),
    ("Legal Counsel", "You will draft commercial contracts and manage external law firms."),
    (
        "Data Analyst",
        "You will build dashboards and analyse product usage for the leadership team.",
    ),
    ("Security Engineer", "You will lead incident response and threat modelling across services."),
    ("Office Manager", "You will keep the London office running and coordinate supplier visits."),
    ("Recruiter", "You will source and close candidates for engineering and sales teams."),
    (
        "Product Designer",
        "You will design flows and prototypes alongside engineers and researchers.",
    ),
    ("Finance Controller", "You will close the books monthly and oversee statutory reporting."),
    ("Support Lead", "You will coach agents and own escalation handling for enterprise customers."),
    (
        "Solutions Architect",
        "You will scope integrations with customer technical teams before sale.",
    ),
]


def _cand(
    job_id: str, title: str, body: str, days: int = 0, company: str = "zorbex", city: str = "London"
) -> Candidate:
    return Candidate(job_id, company, title, city, body, T0 + timedelta(days=days))


def _company_postings() -> list[Candidate]:
    return [_cand(f"j_{i}", t, INTRO + body, days=i) for i, (t, body) in enumerate(ROLES)]


def test_shared_company_intro_does_not_merge_different_roles() -> None:
    assert fuzzy_merges(_company_postings(), PARAMS) == []


def test_a_real_repost_still_merges_among_boilerplate_postings() -> None:
    cands = _company_postings()
    _, body = ROLES[1]
    repost = _cand("j_repost", "Platform Engineer (Kubernetes)", INTRO + body, days=30)
    merges = fuzzy_merges([*cands, repost], PARAMS)
    assert [(m.job_id, m.merged_into) for m in merges] == [("j_repost", "j_1")]


def test_same_body_with_unrelated_titles_is_not_a_duplicate() -> None:
    """Even without enough postings to detect boilerplate, incompatible titles block a merge."""
    body = INTRO + ROLES[0][1]
    cands = [_cand("j_1", "Account Executive", body), _cand("j_2", "Legal Counsel", body, days=1)]
    assert fuzzy_merges(cands, PARAMS) == []


def test_title_compatibility_accepts_rewording_and_rejects_unrelated() -> None:
    assert title_compatible("Senior ML Engineer", "Senior Machine Learning Engineer - Search", 0.5)
    assert title_compatible("Data Analyst", "Data Analyst (London)", 0.5)
    assert not title_compatible("Platform Engineer", "People Advisor", 0.5)
    assert title_compatible("", "Anything", 0.5)  # no title signal: do not block


def test_same_role_in_another_city_is_a_different_posting() -> None:
    """EXP-001 finding: one role posted per city shares its text but is not a duplicate."""
    body = INTRO + ROLES[0][1]
    cands = [
        _cand("j_1", "Account Executive", body, city="Milan"),
        _cand("j_2", "Account Executive", body, days=1, city="Stockholm HQ"),
    ]
    assert fuzzy_merges(cands, PARAMS) == []


def test_location_compatibility_tolerates_formatting_and_missing_values() -> None:
    assert location_compatible("London", "London, United Kingdom", 0.5)
    assert location_compatible("", "Paris", 0.5)
    assert not location_compatible("Milan", "Stockholm HQ", 0.5)


def test_different_seniority_is_a_different_role() -> None:
    """Senior vs staff, new grad vs internship: same text and field, different openings."""
    assert not title_compatible("Staff Product Designer", "Senior Product Designer", 0.5)
    assert title_compatible("ML Engineer", "Senior Machine Learning Engineer, Search", 0.5)
    assert not title_compatible("Engineer, New Grad", "Engineer, Internship", 0.5)
    assert title_compatible("Senior ML Engineer", "Senior Machine Learning Engineer", 0.5)
