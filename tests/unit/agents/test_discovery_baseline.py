"""FR-49: the rule-based discovery baseline (seed lists plus slug probing), no LLM."""

from pathlib import Path

from discovery_helpers import LONDON, NEW_YORK, NOW, FakeAts, default_registry, greenhouse_payload
from odyssean.agents.discovery_baseline import (
    Candidate,
    load_candidates,
    run_baseline,
    slug_variants,
)
from odyssean.agents.discovery_propose import DiscoveryGate
from odyssean.agents.discovery_tools import KnownEmployer
from odyssean.agents.discovery_verify import CountingVerifier, SourcesCheckVerifier
from odyssean.agents.proposals import ProposalStore
from odyssean.config.settings import Settings
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

DECLARED_SUFFIXES = (
    ".greenhouse.io", ".lever.co", ".ashbyhq.com", ".smartrecruiters.com", ".workable.com",
    ".personio.de",
)  # fmt: skip

BOARDS = {
    "larkspur": greenhouse_payload([LONDON, LONDON], company_name="Larkspur AI"),
    "nycorp": greenhouse_payload([NEW_YORK], company_name="Nycorp"),
    "seedco": greenhouse_payload([LONDON], company_name="SeedCo"),
}


def _store(tmp_path: Path) -> ProposalStore:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    store = ProposalStore(engine)
    store.begin_run("run-b", agent="discovery", runtime="baseline")
    return store


def test_slug_variants_come_from_the_name() -> None:
    """FR-49: variants are compact, hyphenated and first-word forms, legal suffixes dropped."""
    assert slug_variants("Larkspur AI Ltd") == ["larkspurai", "larkspur-ai", "larkspur"]
    assert slug_variants("Acme") == ["acme"]
    assert slug_variants("  ") == []


def test_load_candidates_reads_names_and_boards(tmp_path: Path) -> None:
    """FR-49: a seed file may name companies only or give a board too (same columns as import)."""
    path = tmp_path / "seed.csv"
    path.write_text(
        "name,ats_vendor,board_slug\nSeedCo,greenhouse,seedco\nLarkspur AI,,\n\n", encoding="utf-8"
    )
    assert load_candidates(path) == [
        Candidate(name="SeedCo", ats_vendor="greenhouse", board_slug="seedco"),
        Candidate(name="Larkspur AI"),
    ]


async def test_baseline_proposes_without_llm(tmp_path: Path) -> None:
    """FR-49: probing slugs through the verify path proposes only verified, UK, matching boards."""
    store = _store(tmp_path)
    fake = FakeAts(BOARDS)
    verifier = CountingVerifier(
        SourcesCheckVerifier(default_registry(), fake.http(), now=lambda: NOW)
    )
    known = (KnownEmployer(name="Known Co", ats_vendor="greenhouse", board_slug="knownco"),)
    gate = DiscoveryGate(verifier, store, run_id="run-b", known=known)
    candidates = [
        Candidate(name="SeedCo", ats_vendor="greenhouse", board_slug="seedco"),  # seed board
        Candidate(name="Larkspur AI"),  # found by probing "larkspur"
        Candidate(name="Nycorp", ats_vendor="greenhouse", board_slug="nycorp"),  # not UK
        Candidate(name="Ghost Robotics"),  # no board under any variant
        Candidate(name="Known Co"),  # already registered: not probed
    ]
    report = await run_baseline(candidates, verifier, gate, known=known)

    assert [a.name for a in report.accepted] == ["SeedCo", "Larkspur AI"]
    pending = store.list_proposals(status="pending")
    assert sorted(str(p.payload["name"]) for p in pending) == ["Larkspur AI", "SeedCo"]
    assert report.skipped_known == 1
    assert report.fetches == verifier.fetches > 0
    assert report.fetches <= 1 + 18 + 1 + 18  # bounded: variants x vendors for name-only rows
    hosts = {r.url.host for r in fake.requests}
    assert all(h.endswith(DECLARED_SUFFIXES) for h in hosts), hosts
    assert {p.kind for p in store.list_proposals()} == {"employer"}  # dead probes leave no rows
