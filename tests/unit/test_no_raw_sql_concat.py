"""FR-29: all queries are parameterised. A static check bans SQL built by string formatting."""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "atalanta"
SQL_SINKS = {"text", "execute", "exec_driver_sql"}


def find_dynamic_sql(source: str) -> list[int]:
    """Line numbers of SQL sink calls whose first argument is built dynamically."""
    hits: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name not in SQL_SINKS:
            continue
        first = node.args[0]
        is_format_call = (
            isinstance(first, ast.Call)
            and isinstance(first.func, ast.Attribute)
            and first.func.attr == "format"
        )
        if isinstance(first, ast.JoinedStr | ast.BinOp) or is_format_call:
            hits.append(node.lineno)
    return hits


@pytest.mark.parametrize(
    "snippet",
    [
        'conn.execute(f"SELECT * FROM job WHERE id = {job_id}")',
        'text("SELECT * FROM job WHERE id = " + job_id)',
        'conn.exec_driver_sql("DELETE FROM job WHERE id = %s" % job_id)',
        'text("SELECT {}".format(col))',
    ],
)
def test_detector_flags_concatenated_sql(snippet: str) -> None:
    assert find_dynamic_sql(snippet) == [1]


@pytest.mark.parametrize(
    "snippet",
    [
        'conn.execute(text("SELECT * FROM job WHERE id = :id"), {"id": job_id})',
        "conn.execute(select(job).where(job.c.id == job_id))",
        "conn.execute(delete(table))",
    ],
)
def test_detector_allows_parameterised_sql(snippet: str) -> None:
    assert find_dynamic_sql(snippet) == []


def test_no_dynamic_sql_in_source() -> None:
    """FR-29: nothing under src/atalanta builds SQL from strings."""
    offenders = {
        f"{path.relative_to(SRC)}:{line}"
        for path in SRC.rglob("*.py")
        for line in find_dynamic_sql(path.read_text(encoding="utf-8"))
    }
    assert not offenders, f"dynamic SQL found: {sorted(offenders)}"
