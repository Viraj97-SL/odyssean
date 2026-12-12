"""FR-8 (AC-8): employer registry: add, CSV import with duplicate report, list, active filter."""

import os
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine
from typer.testing import CliRunner

from atalanta.cli import app
from atalanta.config.settings import Settings
from atalanta.domain.employer import Employer, make_employer_id
from atalanta.storage.employers import (
    MAX_IMPORT_BYTES,
    EmployerImportError,
    active_boards,
    add_employer,
    import_csv,
    list_employers,
)
from atalanta.storage.engine import create_db_engine
from atalanta.storage.tables import metadata

HEADER = "name,ats_vendor,board_slug,companies_house_number,active\n"


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    eng = create_db_engine(Settings(_env_file=None, data_dir=tmp_path))
    metadata.create_all(eng)
    return eng


def _csv(tmp_path: Path, body: str, name: str = "employers.csv") -> Path:
    path = tmp_path / name
    path.write_text(HEADER + body, encoding="utf-8")
    return path


def test_import_dedups_and_active_filter(engine: Engine, tmp_path: Path) -> None:
    """AC-8: three rows with one duplicate slug store two employers and report the duplicate;
    only active employers are returned for fetching."""
    path = _csv(
        tmp_path,
        "Acme Ltd,greenhouse,acme,,true\n"
        "Globex,lever,globex,,true\n"
        "Acme Limited,Greenhouse,ACME,,true\n",
    )
    with engine.begin() as conn:
        report = import_csv(conn, path)
    assert [e.name for e in report.added] == ["Acme Ltd", "Globex"]
    assert [d.row for d in report.duplicates] == [4]
    assert report.invalid == []
    with engine.connect() as conn:
        assert len(list_employers(conn)) == 2
        assert [e.board_slug for e in active_boards(conn, "greenhouse")] == ["acme"]


def test_inactive_employers_are_not_fetched(engine: Engine, tmp_path: Path) -> None:
    path = _csv(tmp_path, "Acme,greenhouse,acme,,false\nGlobex,greenhouse,globex,,true\n")
    with engine.begin() as conn:
        import_csv(conn, path)
    with engine.connect() as conn:
        assert [e.board_slug for e in active_boards(conn, "greenhouse")] == ["globex"]
        assert len(list_employers(conn)) == 2
        assert [e.name for e in list_employers(conn, active_only=True)] == ["Globex"]


def test_reimport_reports_existing_as_duplicates(engine: Engine, tmp_path: Path) -> None:
    """Importing the same file twice is safe: nothing is added the second time."""
    path = _csv(tmp_path, "Acme,greenhouse,acme,,true\n")
    with engine.begin() as conn:
        import_csv(conn, path)
    with engine.begin() as conn:
        report = import_csv(conn, path)
    assert report.added == []
    assert len(report.duplicates) == 1


def test_invalid_rows_are_reported_not_stored(engine: Engine, tmp_path: Path) -> None:
    """Bad vendor, unsafe slug, blank name and half-specified boards are rejected with a reason."""
    path = _csv(
        tmp_path,
        "Good,greenhouse,good,,true\n"
        "NoVendor,nosuchats,x,,true\n"
        "Evil,greenhouse,../../etc/passwd,,true\n"
        ",greenhouse,blank,,true\n"
        "Half,greenhouse,,,true\n"
        "BadNumber,lever,bad,not-a-number-at-all,true\n"
        "BadFlag,lever,flag,,maybe\n",
    )
    with engine.begin() as conn:
        report = import_csv(conn, path)
    assert [e.name for e in report.added] == ["Good"]
    assert [i.row for i in report.invalid] == [3, 4, 5, 6, 7, 8]
    with engine.connect() as conn:
        assert len(list_employers(conn)) == 1


def test_name_only_employer_is_allowed(engine: Engine, tmp_path: Path) -> None:
    path = _csv(tmp_path, "Initech,,,,true\n")
    with engine.begin() as conn:
        report = import_csv(conn, path)
    assert len(report.added) == 1
    assert report.added[0].board_slug is None


def test_import_requires_expected_columns(engine: Engine, tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text("company,site\nAcme,x\n", encoding="utf-8")
    with engine.begin() as conn, pytest.raises(EmployerImportError, match="name"):
        import_csv(conn, path)


def test_import_refuses_huge_files(engine: Engine, tmp_path: Path) -> None:
    path = tmp_path / "big.csv"
    path.write_bytes(b"x" * (MAX_IMPORT_BYTES + 1))
    with engine.begin() as conn, pytest.raises(EmployerImportError, match="larger"):
        import_csv(conn, path)


def test_import_missing_file(engine: Engine, tmp_path: Path) -> None:
    with engine.begin() as conn, pytest.raises(EmployerImportError, match="cannot read"):
        import_csv(conn, tmp_path / "nope.csv")


def test_add_employer_returns_false_for_duplicate(engine: Engine) -> None:
    employer = Employer(
        employer_id=make_employer_id("Acme", "lever", "acme"),
        name="Acme",
        ats_vendor="lever",
        board_slug="acme",
    )
    with engine.begin() as conn:
        assert add_employer(conn, employer) is True
        assert add_employer(conn, employer) is False


def test_employer_id_is_stable_and_slug_case_insensitive() -> None:
    assert make_employer_id("Acme", "greenhouse", "Acme") == make_employer_id(
        "Other", "greenhouse", "acme"
    )
    assert make_employer_id("Acme Ltd", None, None) == make_employer_id("ACME Limited", None, None)
    assert len(make_employer_id("Acme", None, None)) <= 64


@pytest.mark.parametrize(
    "fields",
    [
        {"ats_vendor": "greenhouse"},  # vendor without slug
        {"board_slug": "acme"},  # slug without vendor
        {"ats_vendor": "unknown", "board_slug": "acme"},
        {"ats_vendor": "lever", "board_slug": "a b"},
        {"ats_vendor": "lever", "board_slug": "a/b"},
        {"companies_house_number": "12"},
    ],
)
def test_employer_model_rejects_bad_fields(fields: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        Employer(employer_id="e1", name="Acme", **fields)


runner = CliRunner()


@pytest.fixture
def _cli_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in [k for k in os.environ if k.startswith("ATALANTA_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ATALANTA_DATA_DIR", str(tmp_path / "data"))


@pytest.mark.usefixtures("_cli_env")
def test_cli_add_import_list(tmp_path: Path) -> None:
    """AC-8: the user can add, import (CSV) and list employers from the CLI."""
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    added = runner.invoke(
        app, ["employers", "add", "Acme Ltd", "--vendor", "greenhouse", "--slug", "acme"]
    )
    assert added.exit_code == 0, added.output
    again = runner.invoke(
        app, ["employers", "add", "Acme Ltd", "--vendor", "greenhouse", "--slug", "acme"]
    )
    assert again.exit_code == 0
    assert "already" in again.output
    path = _csv(tmp_path, "Globex,lever,globex,,true\nAcme,greenhouse,acme,,true\nX,bad,x,,true\n")
    imported = runner.invoke(app, ["employers", "import", str(path)])
    assert imported.exit_code == 0, imported.output
    assert "1 added" in imported.output
    assert "1 duplicate" in imported.output
    assert "1 invalid" in imported.output
    listing = runner.invoke(app, ["employers", "list"])
    assert "Acme Ltd" in listing.output
    assert "globex" in listing.output


@pytest.mark.usefixtures("_cli_env")
def test_cli_without_database_says_to_migrate() -> None:
    result = runner.invoke(app, ["employers", "list"])
    assert result.exit_code == 1
    assert "db migrate" in result.output


@pytest.mark.usefixtures("_cli_env")
def test_cli_import_bad_file_exits_one(tmp_path: Path) -> None:
    runner.invoke(app, ["db", "init"])
    result = runner.invoke(app, ["employers", "import", str(tmp_path / "missing.csv")])
    assert result.exit_code == 1
    assert "cannot read" in result.output
