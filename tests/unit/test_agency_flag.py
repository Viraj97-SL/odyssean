"""FR-20 (AC-20): recruitment agencies are flagged from an alias list and never merged across
companies."""

from datetime import UTC, datetime

import pytest

from atalanta.dedup.agency import AGENCY_ALIASES, is_agency
from atalanta.dedup.exact import exact_merges
from atalanta.dedup.models import Candidate
from atalanta.normalise.company import normalise_company

NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.mark.parametrize("name", ["Harnham", "HARNHAM Ltd", "Michael Page", "The Hays plc"])
def test_listed_agency_is_flagged(name: str) -> None:
    assert is_agency(normalise_company(name))


@pytest.mark.parametrize("name", ["Acme Analytics Limited", "Hayes Brewing Co", "DeepMind"])
def test_ordinary_employer_is_not_flagged(name: str) -> None:
    assert not is_agency(normalise_company(name))


def test_alias_entries_are_already_normalised() -> None:
    """A stale entry (one the normaliser would change) could never match, so reject it."""
    for alias in AGENCY_ALIASES:
        assert normalise_company(alias) == alias


def _cand(job_id: str, company_norm: str) -> Candidate:
    return Candidate(job_id, company_norm, "ML Engineer", "London", "same body", NOW)


def test_agency_posting_is_not_merged_with_another_company() -> None:
    """AC-20: identical title and location from an agency and an employer stay separate."""
    assert exact_merges([_cand("j_1", "harnham"), _cand("j_2", "acme")]) == []
