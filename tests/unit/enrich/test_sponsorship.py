"""FR-25 (AC-25): licensed-sponsor join with recorded method and score, independent of text."""

import pytest
from sqlalchemy import Engine

from odyssean.connectors.sponsor_register import SponsorRow, replace_register
from odyssean.enrich.sponsorship import (
    SponsorIndex,
    load_sponsor_index,
    match_sponsor,
    text_sponsorship,
)
from odyssean.normalise.company import normalise_company
from odyssean.storage.tables import metadata
from pipeline_fakes import NOW


def _index(*names: str) -> SponsorIndex:
    return SponsorIndex.from_names(normalise_company(n) for n in names)


def test_exact_match_after_normalisation() -> None:
    """AC-25: 'Acme Analytics Limited' matches 'ACME ANALYTICS LTD' with method and score."""
    match = match_sponsor(normalise_company("Acme Analytics Limited"), _index("ACME ANALYTICS LTD"))
    assert match.licensed is True
    assert (match.method, match.score) == ("exact", 100.0)
    assert match.matched_name == "acme analytics"


def test_fuzzy_match_records_score() -> None:
    match = match_sponsor("acme analytic services", _index("Acme Analytics Services Ltd"))
    assert match.licensed is True
    assert match.method == "fuzzy"
    assert 92 <= match.score < 100


def test_unrelated_company_is_not_licensed() -> None:
    match = match_sponsor("globex", _index("Acme Analytics Ltd", "Initech"))
    assert (match.licensed, match.method) == (False, "none")


def test_short_names_are_never_fuzzy_matched() -> None:
    assert match_sponsor("abc", _index("abd")).licensed is False


def test_empty_register_is_unknown_not_false() -> None:
    match = match_sponsor("acme", SponsorIndex.from_names([]))
    assert match.licensed is None
    assert match.method == "register_unavailable"


def test_register_join_independent_of_text() -> None:
    """AC-25: 'no visa sponsorship' from a licensed sponsor: licensed true, offers false."""
    licensed = match_sponsor("acme analytics", _index("Acme Analytics Ltd"))
    signal = text_sponsorship("Sorry, we are unable to offer visa sponsorship for this role.")
    assert licensed.licensed is True
    assert signal.offers_sponsorship is False
    unlicensed = match_sponsor("globex", _index("Acme Analytics Ltd"))
    assert unlicensed.licensed is False
    assert text_sponsorship("Visa sponsorship is available.").offers_sponsorship is True


@pytest.mark.parametrize(
    ("text", "offers", "citizens"),
    [
        ("We do not offer sponsorship.", False, None),
        ("No visa sponsorship available", False, None),
        ("Visa sponsorship is available for the right candidate", True, None),
        ("We can sponsor a Skilled Worker visa", True, None),
        ("Must be a British citizen", None, True),
        ("UK nationals only", None, True),
        ("Build models in Python.", None, None),
        ("No sponsorship. We will sponsor a Skilled Worker visa.", False, None),
    ],
)
def test_text_signals(text: str, offers: bool | None, citizens: bool | None) -> None:
    signal = text_sponsorship(text)
    assert (signal.offers_sponsorship, signal.citizens_only) == (offers, citizens)


def test_load_index_reads_sponsor_table(db_engine: Engine) -> None:
    metadata.create_all(db_engine)
    row = SponsorRow(
        org_name="ACME ANALYTICS LTD",
        org_name_norm="acme analytics",
        town_city=None,
        county=None,
        type_rating=None,
        route="Skilled Worker",
    )
    with db_engine.begin() as conn:
        assert load_sponsor_index(conn).is_empty
        replace_register(conn, [row, row], NOW)
        index = load_sponsor_index(conn)
    assert len(index) == 1  # one organisation, however many routes
