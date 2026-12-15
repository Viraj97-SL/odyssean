"""FR-37, T-61: propose stores a pending proposal; approve writes a CSV; no jobs-database write."""

import ast
import hashlib
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine
from typer.testing import CliRunner

import odyssean.agents
from agent_stubs import ScriptedLLM, final_reply, tool_reply
from odyssean.agents.loop import HandWrittenRuntime
from odyssean.agents.proposals import (
    EmployerProposal,
    ProposalError,
    ProposalStore,
    export_employer_csv,
    make_proposal_tool,
)
from odyssean.agents.runtime import AgentSpec
from odyssean.agents.tools import ToolRegistry
from odyssean.cli import app
from odyssean.config.settings import Settings
from odyssean.storage.employers import import_csv
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store
from odyssean.storage.tables import metadata


def _eval_engine(tmp_path: Path) -> Engine:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    return engine


def _jobs_db(tmp_path: Path) -> Path:
    path = tmp_path / "jobs.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    metadata.create_all(engine)
    engine.dispose()
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def _propose(engine: Engine, store: ProposalStore, name: str = "Acme Robotics") -> str:
    """Run an agent whose model proposes one employer; return the run id."""
    registry = ToolRegistry()
    registry.register(
        make_proposal_tool(store, run_id="run-p", kind="employer", model=EmployerProposal)
    )
    spec = AgentSpec(
        name="discovery", instructions="Find.", allowed_tools=frozenset({"propose_employer"})
    )
    store.begin_run("run-p", agent="discovery", runtime="hand-written")
    llm = ScriptedLLM(
        [
            tool_reply("propose_employer", name=name, ats_vendor="greenhouse", board_slug="acme"),
            final_reply(done=True),
        ]
    )
    result = await HandWrittenRuntime(llm, registry).run(spec, {"goal": "find"}, run_id="run-p")
    store.finish_run(result)
    return "run-p"


async def test_propose_approve_csv_no_db_write(tmp_path: Path) -> None:
    """FR-37: propose is pending; approve writes an importable CSV; the jobs db never changes."""
    engine = _eval_engine(tmp_path)
    jobs = _jobs_db(tmp_path)
    before = _digest(jobs)
    store = ProposalStore(engine)
    await _propose(engine, store)

    pending = store.list_proposals(status="pending")
    assert [(p.kind, p.status) for p in pending] == [("employer", "pending")]
    assert pending[0].payload["name"] == "Acme Robotics"
    assert store.get_run("run-p").outcome == "completed"

    approved = store.decide(pending[0].proposal_id, approve=True)
    assert approved.status == "approved"
    csv_path = export_employer_csv(approved, tmp_path / "out" / "employers.csv")

    target = tmp_path / "target.db"
    target_engine = create_engine(f"sqlite:///{target.as_posix()}")
    metadata.create_all(target_engine)
    with target_engine.begin() as conn:
        report = import_csv(conn, csv_path)
    assert [e.name for e in report.added] == ["Acme Robotics"]
    assert report.invalid == []
    assert _digest(jobs) == before, "the agent path never touched the jobs database"


async def test_decisions_are_final_and_reject_works(tmp_path: Path) -> None:
    """FR-37: only a pending proposal can be decided, once; a rejected one exports nothing."""
    store = ProposalStore(_eval_engine(tmp_path))
    await _propose(store.engine, store)
    pid = store.list_proposals()[0].proposal_id
    assert store.decide(pid, approve=False).status == "rejected"
    with pytest.raises(ProposalError):
        store.decide(pid, approve=True)
    with pytest.raises(ProposalError):
        export_employer_csv(store.get(pid), tmp_path / "x.csv")
    with pytest.raises(ProposalError):
        store.decide("nope", approve=True)


def test_employer_payload_is_validated_against_csv_injection() -> None:
    """T-60: spreadsheet formulas, half a board and unknown vendors never become a proposal."""
    for bad in (
        {"name": '=HYPERLINK("http://x")'},
        {"name": "+44 Ltd"},
        {"name": "@cmd"},
        {"name": "Acme", "ats_vendor": "greenhouse"},
        {"name": "Acme", "ats_vendor": "myvendor", "board_slug": "acme"},
        {"name": "Acme", "extra": "x"},
    ):
        with pytest.raises(ValidationError):
            EmployerProposal.model_validate(bad)


def test_agents_package_has_no_jobs_db_or_delivery_import() -> None:
    """FR-37, T-61: static guard: no module of the agents package can write the jobs database."""
    forbidden = (
        "odyssean.storage.employers",
        "odyssean.storage.tables",
        "odyssean.storage.runs",
        "odyssean.storage.run_sources",
        "odyssean.storage.layers",
        "odyssean.storage.migrate",
        "odyssean.delivery",
        "odyssean.apply",
        "odyssean.services",
    )
    for source in Path(odyssean.agents.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            for name in names:
                assert not name.startswith(forbidden), f"{source.name} imports {name}"


async def test_cli_list_approve_reject(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-37: `agent list|approve|reject` work on the eval store and write the CSV to --out."""
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    engine = _eval_engine(tmp_path)
    store = ProposalStore(engine)
    await _propose(engine, store)
    runner = CliRunner()
    listed = runner.invoke(app, ["agent", "list"])
    assert listed.exit_code == 0, listed.output
    assert "Acme Robotics" in listed.output
    pid = store.list_proposals()[0].proposal_id
    out = tmp_path / "approved.csv"
    done = runner.invoke(app, ["agent", "approve", pid, "--out", str(out)])
    assert done.exit_code == 0, done.output
    assert out.read_text(encoding="utf-8").splitlines()[1].startswith("Acme Robotics")
    again = runner.invoke(app, ["agent", "approve", pid, "--out", str(out)])
    assert again.exit_code != 0
    assert runner.invoke(app, ["agent", "reject", "missing"]).exit_code != 0
