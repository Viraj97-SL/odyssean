"""FR-39, FR-37: only a verified, UK, name-matched board becomes a proposal; the rest say why."""

from pathlib import Path

import pytest
from sqlalchemy import Engine

from discovery_helpers import LONDON, NEW_YORK, NOW, FakeAts, default_registry, greenhouse_payload
from odyssean.agents.discovery_acceptance import judge, names_match
from odyssean.agents.discovery_propose import DiscoveryGate, ProposeEmployerArgs
from odyssean.agents.discovery_tools import KnownEmployer
from odyssean.agents.discovery_verify import BoardCheck, SourcesCheckVerifier
from odyssean.agents.proposals import ProposalStore
from odyssean.config.settings import Settings
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

BOARDS = {
    "larkspur": greenhouse_payload([LONDON, LONDON], company_name="Larkspur AI"),
    "otherco": greenhouse_payload([LONDON], company_name="Other Co"),
    "nycorp": greenhouse_payload([NEW_YORK, NEW_YORK], company_name="Nycorp"),
}


def _store(tmp_path: Path) -> tuple[Engine, ProposalStore]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    store = ProposalStore(engine)
    store.begin_run("run-a", agent="discovery", runtime="hand-written")
    return engine, store


def _check(**overrides: object) -> BoardCheck:
    base: dict[str, object] = {
        "ats_vendor": "greenhouse",
        "board_slug": "larkspur",
        "status": "ok",
        "postings": 2,
        "uk_postings": 1,
        "reported_name": "larkspur",
    }
    return BoardCheck.model_validate({**base, **overrides})


async def test_only_verified_uk_name_matched(tmp_path: Path) -> None:
    """FR-39, AC-39: a live matching UK board is accepted; wrong name, dead and non-UK are not."""
    _, store = _store(tmp_path)
    verifier = SourcesCheckVerifier(default_registry(), FakeAts(BOARDS).http(), now=lambda: NOW)
    gate = DiscoveryGate(verifier, store, run_id="run-a")
    cases = [
        ("Larkspur AI", "larkspur"),  # live, UK, name matches
        ("Larkspur Labs", "otherco"),  # live UK board of another company
        ("Ghost Ltd", "ghost"),  # dead slug
        ("Larkspur NY", "nycorp"),  # live but no UK posting (name also differs)
        ("Nycorp", "nycorp"),  # live, name matches, but not UK
    ]
    outcomes = [
        await gate.propose(ProposeEmployerArgs(name=n, ats_vendor="greenhouse", board_slug=s))
        for n, s in cases
    ]
    assert [o.disposition for o in outcomes] == [
        "pending",
        "rejected_unverified",
        "rejected_unverified",
        "rejected_unverified",
        "rejected_unverified",
    ]
    assert [o.reason for o in outcomes[1:]] == [
        "name_mismatch",
        "status_not_ok:degraded",
        "name_mismatch",
        "no_uk_posting",
    ]
    pending = store.list_proposals(status="pending")
    assert [(p.kind, p.payload["name"]) for p in pending] == [("employer", "Larkspur AI")]
    unverified = [p for p in store.list_proposals() if p.kind == "employer_unverified"]
    assert len(unverified) == 4
    assert all(p.status == "rejected" for p in unverified)
    assert {str(p.payload["reason"]) for p in unverified} >= {"name_mismatch", "no_uk_posting"}


def test_name_match_rule_is_stated_and_strict() -> None:
    """FR-39: names match after normalisation; a slug may stand for the leading words only."""
    assert names_match("Larkspur AI Ltd", "larkspur-ai")
    assert names_match("Larkspur AI", "larkspur")  # reported slug is a leading-word prefix
    assert names_match("The Acme Robotics Company", "Acme Robotics")
    assert not names_match("Acme Robotics", "acme-dental")
    assert not names_match("Larkspur", "larkspur-ai")  # reported is longer than proposed
    assert not names_match("Larkspur AI", None)
    assert not names_match("Larkspur AI", "")


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"status": "degraded"}, "status_not_ok:degraded"),
        ({"status": "refused"}, "status_not_ok:refused"),
        ({"postings": 0, "uk_postings": 0}, "no_postings"),
        ({"reported_name": "acme"}, "name_mismatch"),
        ({"uk_postings": 0}, "no_uk_posting"),
        ({}, "accepted"),
    ],
)
def test_judge_orders_reasons(overrides: dict[str, object], reason: str) -> None:
    """FR-39: status first, then postings, then name, then UK."""
    verdict = judge(_check(**overrides), "Larkspur")
    assert verdict.reason == reason
    assert verdict.accepted == (reason == "accepted")


async def test_duplicates_and_known_boards_are_not_reproposed(tmp_path: Path) -> None:
    """FR-39: a board already in the registry or already proposed in this run costs nothing."""
    _, store = _store(tmp_path)
    fake = FakeAts(BOARDS)
    verifier = SourcesCheckVerifier(default_registry(), fake.http(), now=lambda: NOW)
    known = (KnownEmployer(name="Other Co", ats_vendor="greenhouse", board_slug="OtherCo"),)
    gate = DiscoveryGate(verifier, store, run_id="run-a", known=known)
    args = ProposeEmployerArgs(name="Larkspur AI", ats_vendor="greenhouse", board_slug="larkspur")
    first = await gate.propose(args)
    again = await gate.propose(args)
    registered = await gate.propose(
        ProposeEmployerArgs(name="Other Co", ats_vendor="greenhouse", board_slug="otherco")
    )
    assert (first.disposition, again.disposition) == ("pending", "duplicate")
    assert registered.reason == "already_known"
    assert len(fake.requests) == 1
