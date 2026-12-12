"""Employer registry storage and CSV import (FR-8).

CSV columns: `name` (required), `ats_vendor`, `board_slug`, `companies_house_number`, `active`
(true/false, default true). Rows are validated one by one; bad rows are reported with their
line number and reason and never stored, duplicates (same board, or same name when there is no
board) are reported and skipped, so importing a file twice is safe.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from pydantic import ValidationError
from sqlalchemy import Connection, insert, select

from atalanta.domain.employer import Employer, make_employer_id
from atalanta.storage.tables import employer as employer_table

MAX_IMPORT_BYTES: Final = 2 * 1024 * 1024
MAX_IMPORT_ROWS: Final = 20_000
_TRUE: Final = frozenset({"", "true", "yes", "1", "y"})
_FALSE: Final = frozenset({"false", "no", "0", "n"})


class EmployerImportError(Exception):
    """The file as a whole cannot be imported (unreadable, too large, wrong columns)."""


@dataclass(frozen=True)
class RowProblem:
    row: int  # 1 is the header, so the first employer is row 2
    name: str
    reason: str


@dataclass
class ImportReport:
    added: list[Employer] = field(default_factory=list)
    duplicates: list[RowProblem] = field(default_factory=list)
    invalid: list[RowProblem] = field(default_factory=list)


def add_employer(conn: Connection, employer: Employer) -> bool:
    """Insert an employer; False (and no change) if it is already registered."""
    exists = conn.execute(
        select(employer_table.c.employer_id).where(
            employer_table.c.employer_id == employer.employer_id
        )
    ).first()
    if exists is not None:
        return False
    conn.execute(insert(employer_table).values(**employer.model_dump()))
    return True


def list_employers(conn: Connection, *, active_only: bool = False) -> list[Employer]:
    query = select(employer_table).order_by(employer_table.c.name, employer_table.c.employer_id)
    if active_only:
        query = query.where(employer_table.c.active.is_(True))
    return [Employer(**row) for row in conn.execute(query).mappings()]


def active_boards(conn: Connection, ats_vendor: str) -> list[Employer]:
    """Active employers with a board on `ats_vendor`: what an ATS connector fetches."""
    query = (
        select(employer_table)
        .where(employer_table.c.ats_vendor == ats_vendor, employer_table.c.active.is_(True))
        .order_by(employer_table.c.board_slug)
    )
    return [Employer(**row) for row in conn.execute(query).mappings()]


def _read_rows(path: Path) -> list[dict[str, str]]:
    try:
        if path.stat().st_size > MAX_IMPORT_BYTES:
            raise EmployerImportError(f"{path.name} is larger than {MAX_IMPORT_BYTES} bytes")
        text = path.read_text(encoding="utf-8-sig")
        reader = csv.DictReader(text.splitlines())
        if reader.fieldnames is None or "name" not in reader.fieldnames:
            raise EmployerImportError("the CSV needs a header row with at least a `name` column")
        rows = [{k: (v or "").strip() for k, v in row.items() if k} for row in reader]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise EmployerImportError(f"cannot read {path.name}: {type(exc).__name__}") from exc
    if len(rows) > MAX_IMPORT_ROWS:
        raise EmployerImportError(f"more than {MAX_IMPORT_ROWS} rows")
    return rows


def _parse_active(value: str) -> bool:
    lowered = value.lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise ValueError(f"active must be true or false, got {value!r}")


def _employer_from_row(row: dict[str, str]) -> Employer:
    name = row.get("name", "")
    vendor = row.get("ats_vendor") or None
    slug = row.get("board_slug") or None
    return Employer(
        employer_id=make_employer_id(name, vendor, slug),
        name=name,
        ats_vendor=vendor,
        board_slug=slug,
        companies_house_number=(row.get("companies_house_number") or "").upper() or None,
        active=_parse_active(row.get("active", "")),
    )


def _first_error(exc: ValueError) -> str:
    if isinstance(exc, ValidationError):
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return f"{where}: {first['msg']}" if where else str(first["msg"])
    return str(exc)


def import_csv(conn: Connection, path: Path) -> ImportReport:
    """Import employers from a CSV file inside the caller's transaction."""
    report = ImportReport()
    for number, row in enumerate(_read_rows(path), start=2):
        name = row.get("name", "")
        try:
            employer = _employer_from_row(row)
        except ValueError as exc:  # pydantic's ValidationError is a ValueError
            report.invalid.append(RowProblem(number, name, _first_error(exc)))
            continue
        if add_employer(conn, employer):
            report.added.append(employer)
        else:
            report.duplicates.append(RowProblem(number, name, "already registered"))
    return report
