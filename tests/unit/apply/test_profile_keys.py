"""A22, FR-18: the apply key view of a SPEC-002 profile has only keys with a real source."""

from mock_ats.apply_profile import synthetic_candidate_profile
from mock_ats.truth import SCALAR_PROFILE_KEYS
from odyssean.apply.profile_keys import flatten_profile
from odyssean.profile.models import CandidateProfile, UserFacts


def test_identity_roles_education_and_user_facts_are_flattened() -> None:
    keys = flatten_profile(synthetic_candidate_profile())
    assert keys["full_name"] == "Morgan Ellery"
    assert (keys["first_name"], keys["last_name"]) == ("Morgan", "Ellery")
    assert keys["current_employer"] == "Contoso Retail Ltd"  # most recent role is index 0
    assert keys["work_history.2.title"] == "Junior Analyst"
    assert keys["education.0.end_year"] == "2018"
    assert keys["notice_period"] == "1 month"
    assert keys["right_to_work_uk"] == "Yes"


def test_keys_without_a_source_are_absent_not_guessed() -> None:
    bare = CandidateProfile(profile_id="p", parse_method="rules", source_file_hash="1" * 64)
    assert flatten_profile(bare) == {}
    keys = flatten_profile(synthetic_candidate_profile())
    for missing in ("city", "country", "github_url", "years_experience"):
        assert missing not in keys


def test_sensitive_values_come_only_from_user_facts() -> None:
    profile = synthetic_candidate_profile().model_copy(update={"user_facts": UserFacts()})
    keys = flatten_profile(profile)
    assert not {"notice_period", "salary_expectation", "right_to_work_uk"} & set(keys)


def test_every_key_is_in_the_truth_vocabulary() -> None:
    from mock_ats.apply_profile import is_known_profile_key

    assert all(is_known_profile_key(k) for k in flatten_profile(synthetic_candidate_profile()))
    assert SCALAR_PROFILE_KEYS  # the vocabulary this module feeds is non-empty
