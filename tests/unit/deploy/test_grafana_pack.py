"""FR-52, FR-53, T-67: the Grafana pack is provisioned, credential-free and read-only (L85, L86)."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine, insert, text

from odyssean.storage.tables import (
    ai_metric,
    dedup_merge,
    job_observation,
    run,
    run_source,
    snapshot,
    source_status,
)
from snapshot_helpers import seed_jobs

PACK = Path(__file__).resolve().parents[3] / "deploy" / "grafana"
COMPOSE = PACK / "docker-compose.example.yml"
ENV_EXAMPLE = PACK / ".env.grafana.example"
ROLE_SQL = PACK / "readonly-role.sql"
DATASOURCE = PACK / "provisioning" / "datasources" / "odyssean.yml"
PROVIDER = PACK / "provisioning" / "dashboards" / "dashboards.yml"
DASHBOARD = PACK / "dashboards" / "odyssean.json"

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "postgres", "grafana"}
ENV_REF = re.compile(r"^\$\{[A-Z][A-Z0-9_]*(:-[^}]*)?\}$")


def _pack_text_files() -> list[Path]:
    return [p for p in PACK.rglob("*") if p.is_file()]


def test_json_no_credentials_loopback() -> None:
    """FR-52, T-67: files parse, hold no credential or foreign host, and bind to loopback."""
    yaml.safe_load(PROVIDER.read_text(encoding="utf-8"))
    json.loads(DASHBOARD.read_text(encoding="utf-8"))
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    for name, service in compose["services"].items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name} publishes {port} beyond loopback"
    for path in _pack_text_files():
        text = path.read_text(encoding="utf-8")
        for host in re.findall(r"(?:https?|postgres(?:ql)?)://(?:[^@/\s]*@)?([\w.-]+)", text):
            assert host in ALLOWED_HOSTS, f"{path.name} names host {host!r}"
        if path == ENV_EXAMPLE:
            continue
        literal = re.search(
            r"(?i)(password|secret|token)[\"']?\s*[:=]\s*[\"']?(?!\$)[^\s\"',]", text
        )
        assert literal is None, f"{path.name} holds a literal credential"


def test_credentials_only_from_environment() -> None:
    """FR-52: every credential-bearing field in the YAML is an environment reference."""
    source = yaml.safe_load(DATASOURCE.read_text(encoding="utf-8"))["datasources"][0]
    assert ENV_REF.match(source["user"])
    assert ENV_REF.match(source["secureJsonData"]["password"])
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    for service in compose["services"].values():
        assert service.get("env_file"), "credentials come from an env file"
        for key, value in (service.get("environment") or {}).items():
            if re.search(r"(?i)password|secret|token", key):
                assert ENV_REF.match(str(value)), f"{key} is a literal"
    placeholders = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "change-me" in placeholders


def test_env_file_is_git_ignored_and_example_is_not() -> None:
    """FR-52: `.env.grafana` is ignored, only the placeholder example is tracked."""
    ignore = (PACK.parents[1] / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env.*" in ignore
    assert "!.env.grafana.example" in ignore
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    for service in compose["services"].values():
        assert service["env_file"] == [".env.grafana"]


def test_images_are_pinned() -> None:
    """T-67: image tags are exact versions, never `latest` or a bare name."""
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    for service in compose["services"].values():
        tag = service["image"].partition(":")[2]
        assert re.fullmatch(r"\d+(\.\d+)+", tag), service["image"]


def test_readonly_role_used() -> None:
    """FR-52: the datasource user is the read-only role, which can only SELECT."""
    env: dict[str, str] = dict(
        line.split("=", 1)
        for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.startswith("#")
    )
    sql = ROLE_SQL.read_text(encoding="utf-8")
    assert env["GRAFANA_RO_USER"] in sql
    source = yaml.safe_load(DATASOURCE.read_text(encoding="utf-8"))["datasources"][0]
    assert source["user"] == "${GRAFANA_RO_USER}"
    assert "NOSUPERUSER" in sql
    assert "default_transaction_read_only" in sql
    assert not re.search(r"(?i)\bGRANT\s+(ALL|INSERT|UPDATE|DELETE|TRUNCATE)\b", sql)
    assert not re.search(r"(?i)ALL TABLES", sql), "grant per table, never on all tables"
    assert "description_text" not in sql
    assert "raw_posting" not in sql


@pytest.fixture(scope="module")
def dashboard() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    return loaded


def test_dashboard_uses_datasource_uid(dashboard: dict[str, Any]) -> None:
    """AC-61: panels refer to the provisioned datasource by uid."""
    uid = yaml.safe_load(DATASOURCE.read_text(encoding="utf-8"))["datasources"][0]["uid"]
    for panel in dashboard["panels"]:
        assert panel["datasource"]["uid"] == uid


# -- L86: panel queries run against seeded data ------------------------------------------------

TIME_RANGE_MACRO = re.compile(r"\$__")


def _panel(dashboard: dict[str, Any], title: str) -> dict[str, Any]:
    matches = [p for p in dashboard["panels"] if p["title"] == title]
    assert len(matches) == 1, title
    panel: dict[str, Any] = matches[0]
    return panel


def _seed_main(engine: Engine) -> None:
    stamp = datetime(2026, 12, 9, 10, tzinfo=UTC)
    jobs = [
        {"job_id": "a1", "role_family": "other", "seniority": "unknown", "salary_source": "none"},
        {"job_id": "a2", "role_family": "ml_engineer", "seniority": "mid", "salary_source": "text"},
        {"job_id": "a3", "role_family": "other", "seniority": "senior", "salary_source": "none"},
        {"job_id": "a4", "role_family": "mlops", "seniority": "unknown", "salary_source": "none"},
        {"job_id": "b1", "role_family": "ml_engineer", "seniority": "mid", "salary_source": "none"},
        {"job_id": "b2", "role_family": "ml_engineer", "seniority": "mid", "salary_source": "none"},
    ]
    seed_jobs(engine, jobs)
    with engine.begin() as conn:
        for rid, status in (("r49", "ok"), ("r50", "failed"), ("r51", "ok")):
            conn.execute(insert(run).values(run_id=rid, started_at=stamp, status=status))
        conn.execute(
            insert(run_source).values(run_id="r49", source="greenhouse", status="ok", postings=4)
        )
        conn.execute(
            insert(source_status).values(
                source_id="greenhouse",
                last_run_id="r49",
                status="ok",
                last_attempt_at=stamp,
                consecutive_failures=0,
            )
        )
        for sid, week, rid in (
            (1, "2026-W49", "r49"),
            (2, "2026-W49", "r49"),
            (3, "2026-W50", "r50"),
        ):
            conn.execute(
                insert(snapshot).values(
                    snapshot_id=sid, week=week, run_id=rid, built_at=stamp, params={}
                )
            )
        for rid, ids in (("r49", ["a1", "a2", "a3", "a4"]), ("r50", ["b1", "b2"])):
            for job_id in ids:
                conn.execute(
                    insert(job_observation).values(
                        run_id=rid, job_id=job_id, source="greenhouse", seen_at=stamp, is_open=True
                    )
                )
        conn.execute(
            insert(dedup_merge).values(
                job_id="a3",
                merged_into="a2",
                cluster_id="a2",
                rule="exact_key",
                similarity=1.0,
                params={},
            )
        )
        conn.execute(
            insert(ai_metric),
            [
                {"metric": "llm_cost_usd", "day": date(2026, 12, 9), "dimension": "m-x",
                 "value": 0.5, "n": 3, "exported_at": stamp},
                {"metric": "judge_kappa", "day": date(2026, 12, 9), "dimension": "judge-a",
                 "value": 0.61, "n": 150, "exported_at": stamp},
            ],
        )  # fmt: skip


def _rows(engine: Engine, dashboard: dict[str, Any], title: str) -> list[dict[str, Any]]:
    sql = _panel(dashboard, title)["targets"][0]["rawSql"]
    assert not TIME_RANGE_MACRO.search(sql), "panel SQL must run outside Grafana"
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(sql))]


def test_panel_queries_on_seeded_data(db_engine: Engine, dashboard: dict[str, Any]) -> None:
    """FR-53, AC-61: each panel's SQL returns the expected value on seeded data."""
    _seed_main(db_engine)
    near = pytest.approx
    assert {r["status"]: r["runs"] for r in _rows(db_engine, dashboard, "Runs by status")} == {
        "ok": 2,
        "failed": 1,
    }
    assert len(_rows(db_engine, dashboard, "Recent runs")) == 3
    assert _rows(db_engine, dashboard, "Source status")[0]["source_id"] == "greenhouse"
    assert _rows(db_engine, dashboard, "Source outcomes by run")[0]["postings"] == 4
    other = {r["week"]: r for r in _rows(db_engine, dashboard, "Role family other rate per week")}
    assert other["2026-W49"]["rate"] == near(0.5)  # latest snapshot only; a1 and a3 of four
    assert other["2026-W50"]["rate"] == near(0.0)
    unknown = _rows(db_engine, dashboard, "Seniority unknown rate per week")
    assert {r["week"]: r["rate"] for r in unknown}["2026-W49"] == near(0.5)
    salary = _rows(db_engine, dashboard, "Salary parse rate per week")
    assert {r["week"]: r["rate"] for r in salary} == {"2026-W49": near(0.25), "2026-W50": near(0.0)}
    merge = _rows(db_engine, dashboard, "Dedup merge rate per week")
    assert {r["week"]: r["rate"] for r in merge}["2026-W49"] == near(0.25)
    cost = _rows(db_engine, dashboard, "LLM cost per day and model")
    assert (cost[0]["model"], cost[0]["cost_usd"]) == ("m-x", near(0.5))
    judge = _rows(db_engine, dashboard, "Judge agreement (EXP-021)")
    assert (judge[0]["arm"], judge[0]["kappa"]) == ("judge-a", near(0.61))


def test_panel_tables_are_granted_to_the_readonly_role(dashboard: dict[str, Any]) -> None:
    """FR-52, T-67: the role reads exactly the tables the panels use, and no panel writes."""
    sql_text = ROLE_SQL.read_text(encoding="utf-8")
    granted = set(re.findall(r"'([a-z_]+)'", sql_text.split("unnest")[1]))
    used: set[str] = set()
    for panel in dashboard["panels"]:
        sql = panel["targets"][0]["rawSql"]
        assert re.match(r"(?is)\s*select\b", sql)
        used |= set(re.findall(r"(?i)\b(?:from|join)\s+([a-z_]+)", sql))
    assert used <= granted
    assert len(dashboard["panels"]) >= 10
