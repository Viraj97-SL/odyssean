"""FR-24 (AC-24): work model, structured fields beat text and conflicts are recorded."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.domain.job import WorkModel
from odyssean.enrich.work_model import derive_work_model

W = WorkModel


def test_structured_beats_text() -> None:
    """AC-24: Lever workplaceType=remote beats 'office-based' text; the conflict is recorded."""
    result = derive_work_model(
        workplace_type_raw="remote", description="This role is office-based in our London HQ."
    )
    assert result.work_model == W.REMOTE
    assert result.source == "structured"
    assert result.conflict == {"text_value": "onsite", "text_rule": "onsite_phrase"}
    provenance = result.provenance()
    assert provenance["source"] == "structured"
    assert provenance["conflict"]["text_value"] == "onsite"


def test_agreeing_structured_and_text_have_no_conflict() -> None:
    """FR-24: no conflict entry when both say the same."""
    result = derive_work_model(workplace_type_raw="Hybrid", description="Hybrid working, 3 days in")
    assert (result.work_model, result.conflict) == (W.HYBRID, None)
    assert "conflict" not in result.provenance()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("remote", W.REMOTE), ("Remote", W.REMOTE), ("FULLY REMOTE", W.REMOTE),
        ("hybrid", W.HYBRID), ("Hybrid", W.HYBRID),
        ("onsite", W.ONSITE), ("OnSite", W.ONSITE), ("on-site", W.ONSITE), ("In Office", W.ONSITE),
    ],
)  # fmt: skip
def test_structured_vocabulary(raw: str, expected: WorkModel) -> None:
    """FR-24: Lever and Ashby workplace types map to the enum."""
    result = derive_work_model(workplace_type_raw=raw)
    assert (result.work_model, result.source) == (expected, "structured")


def test_ashby_is_remote_flag() -> None:
    """FR-24: isRemote=true means remote; false carries no information."""
    assert derive_work_model(is_remote=True).work_model == W.REMOTE
    unknown = derive_work_model(is_remote=False)
    assert (unknown.work_model, unknown.source) == (W.UNKNOWN, "none")
    from_text = derive_work_model(is_remote=False, location_raw="Hybrid - London")
    assert from_text.work_model == W.HYBRID


def test_unrecognised_structured_value_falls_back_to_text() -> None:
    """FR-24: an unknown vendor value is ignored, not trusted."""
    result = derive_work_model(workplace_type_raw="flexi-ish", title="Remote ML Engineer")
    assert (result.work_model, result.source) == (W.REMOTE, "text")


@pytest.mark.parametrize(
    ("title", "location", "description", "expected", "rule"),
    [
        ("Remote Data Scientist", None, None, W.REMOTE, "remote_word"),
        ("Data Scientist", "Remote - UK", None, W.REMOTE, "remote_word"),
        ("Data Scientist", "London (Hybrid)", None, W.HYBRID, "hybrid_word"),
        ("ML Engineer", "London", "Hybrid: 2 days a week in the office.", W.HYBRID, "hybrid_word"),
        ("ML Engineer", "London", "In the office 3 days per week.", W.HYBRID, "days_in_office"),
        ("ML Engineer", "London", "This is a fully remote position.", W.REMOTE, "remote_phrase"),
        ("ML Engineer", "London", "We are remote-first.", W.REMOTE, "remote_phrase"),
        ("ML Engineer", "London", "Office-based role in Shoreditch.", W.ONSITE, "onsite_phrase"),
        ("ML Engineer", "London", "On-site five days a week.", W.ONSITE, "onsite_phrase"),
        ("ML Engineer", "London", "No remote working available.", W.ONSITE, "onsite_phrase"),
        ("ML Engineer", "London", "Hybrid; office-based team.", W.HYBRID, "hybrid_word"),
        ("Remote Sensing Scientist", "Oxford", None, W.UNKNOWN, None),
        ("ML Engineer", "London", "You will manage remote teams and servers.", W.UNKNOWN, None),
        ("ML Engineer", "London", None, W.UNKNOWN, None),
        ("", None, None, W.UNKNOWN, None),
    ],
)  # fmt: skip
def test_text_rules(
    title: str, location: str | None, description: str | None, expected: WorkModel, rule: str | None
) -> None:
    """FR-24: title and location are strong signals, the description opening a weaker one."""
    result = derive_work_model(title=title, location_raw=location, description=description)
    assert (result.work_model, result.rule) == (expected, rule)
    assert result.source == ("text" if rule else "none")


def test_description_scan_is_bounded() -> None:
    """NFR-2: only the opening of a long description is read."""
    late = "filler text. " * 1000 + "fully remote"
    assert derive_work_model(description=late).work_model == W.UNKNOWN
    assert derive_work_model(description="x" * 2_000_000).work_model == W.UNKNOWN


@given(
    st.sampled_from(["remote", "hybrid", "onsite"]), st.text(max_size=300), st.text(max_size=100)
)
def test_structured_always_wins(raw: str, description: str, title: str) -> None:
    """FR-24 property: a recognised structured value is the result whatever the text says."""
    result = derive_work_model(workplace_type_raw=raw, title=title, description=description)
    assert result.work_model.value == raw
    assert result.source == "structured"
    if result.conflict:
        assert result.conflict["text_value"] != raw


@given(st.text(max_size=200), st.text(max_size=200), st.one_of(st.none(), st.text(max_size=500)))
def test_total_on_arbitrary_input(title: str, location: str, description: str | None) -> None:
    """FR-24 property: never raises; `unknown` comes only with no rule."""
    result = derive_work_model(title=title, location_raw=location, description=description)
    assert (result.work_model == W.UNKNOWN) == (result.rule is None)
