"""FR-31, T-03, C75: htmx is vendored with a provenance manifest, served locally, no CDN."""

import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from odyssean.config.settings import UISettings
from odyssean.ui.app import STATIC_DIR, TEMPLATES_DIR, create_app

BASE = "http://127.0.0.1:8765"
VENDOR = STATIC_DIR / "vendor"
MANIFEST = VENDOR / "htmx.provenance.json"
EXTERNAL_URL = re.compile(r"(?:https?:)?//[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}", re.IGNORECASE)


def _sri(data: bytes) -> str:
    return "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()


def _manifest() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(MANIFEST.read_text(encoding="utf-8"))
    return loaded


def _client() -> TestClient:
    return TestClient(create_app(UISettings()), base_url=BASE)


@pytest.mark.threat("T-03")
def test_htmx_hash_matches_manifest_and_no_external_urls() -> None:
    """FR-31: the vendored files equal the recorded hashes, and nothing loads from a CDN."""
    manifest = _manifest()
    assert manifest["package"] == "htmx.org"
    assert manifest["version"] == "2.0.11"
    assert manifest["license"] == "0BSD"
    for entry in manifest["files"]:
        data = (VENDOR / entry["file"]).read_bytes()
        assert _sri(data) == entry["integrity"], entry["file"]
        assert hashlib.sha256(data).hexdigest() == entry["sha256"], entry["file"]
    shipped = [*TEMPLATES_DIR.rglob("*.html"), *VENDOR.glob("htmx*.js"), *VENDOR.glob("*LICENSE*")]
    assert shipped
    for path in shipped:
        text = path.read_text(encoding="utf-8")
        assert EXTERNAL_URL.search(text) is None, f"{path.name} refers to an external host"


def test_license_text_is_vendored_with_the_script() -> None:
    licence = (VENDOR / "htmx.LICENSE").read_text(encoding="utf-8")
    assert "Zero-Clause BSD" in licence
    assert "htmx.LICENSE" in {e["file"] for e in _manifest()["files"]}


def test_static_files_are_served_locally_and_match_the_manifest() -> None:
    client = _client()
    response = client.get("/static/vendor/htmx.min.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    assert "content-security-policy" in response.headers
    entry = next(e for e in _manifest()["files"] if e["file"] == "htmx.min.js")
    assert _sri(response.content) == entry["integrity"]


@pytest.mark.threat("T-03")
def test_static_serving_only_exposes_the_static_directory() -> None:
    client = _client()
    assert client.get("/static/vendor/").status_code == 404
    assert client.get("/static/").status_code == 404
    assert client.get("/static/../security.py").status_code == 404
    assert client.get("/static/%2e%2e/security.py").status_code == 404
    assert client.get("/static/vendor/missing.js").status_code == 404
    assert client.post("/static/vendor/htmx.min.js").status_code in {403, 405}


def test_index_loads_htmx_from_the_local_path_with_csp_safe_config() -> None:
    """The page links the vendored copy and turns off htmx's inline style and eval features."""
    html = _client().get("/").text
    assert 'src="/static/vendor/htmx.min.js"' in html
    config = re.search(r'<meta name="htmx-config" content=\'([^\']+)\'', html)
    assert config is not None
    settings = json.loads(config.group(1))
    assert settings["includeIndicatorStyles"] is False
    assert settings["allowEval"] is False
    assert EXTERNAL_URL.search(html) is None


def test_static_directory_is_inside_the_package() -> None:
    assert Path(STATIC_DIR).is_dir()
    assert STATIC_DIR.parent.name == "ui"
