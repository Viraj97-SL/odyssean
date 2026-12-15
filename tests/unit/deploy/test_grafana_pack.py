"""FR-52, FR-53, T-67: the Grafana pack is provisioned, credential-free and read-only (L85, L86)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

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
