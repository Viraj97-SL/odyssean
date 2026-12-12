"""FR-31 (AC-31, T-36): loopback bind, Host allowlist, CSP, CSRF, escaping."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from atalanta.config.settings import UISettings
from atalanta.ui.app import create_app
from atalanta.ui.csrf import CsrfSigner
from atalanta.ui.server import BindRefusedError, resolve_bind, serve

BASE = "http://127.0.0.1:8765"


def _client(**kwargs: Any) -> TestClient:
    return TestClient(create_app(UISettings(), **kwargs), base_url=BASE)


@pytest.mark.threat("T-36")
def test_loopback_bind_and_foreign_host_400() -> None:
    """AC-31: default bind is 127.0.0.1; a foreign Host header gets 400."""
    assert resolve_bind(UISettings()) == ("127.0.0.1", 8765)
    client = _client()
    assert client.get("/").status_code == 200
    assert client.get("/", headers={"Host": "evil.example:8765"}).status_code == 400
    assert client.get("/", headers={"Host": "127.0.0.1:9999"}).status_code == 400
    assert client.get("/", headers={"Host": "localhost:8765"}).status_code == 200
    assert client.get("/", headers={"Host": "[::1]:8765"}).status_code == 200


@pytest.mark.threat("T-36")
def test_rebinding_host_gets_security_headers_too() -> None:
    response = _client().get("/", headers={"Host": "evil.example"})
    assert response.status_code == 400
    assert "content-security-policy" in response.headers


def test_non_loopback_refused_without_flag() -> None:
    """AC-31: `--host 0.0.0.0` without the acknowledgement is an error."""
    with pytest.raises(BindRefusedError):
        resolve_bind(UISettings(), host="0.0.0.0")  # noqa: S104
    assert resolve_bind(UISettings(), host="0.0.0.0", acknowledged_no_auth=True)[0] == "0.0.0.0"  # noqa: S104
    allowed = UISettings(host="0.0.0.0", allow_non_loopback=True)  # noqa: S104
    assert resolve_bind(allowed)[0] == "0.0.0.0"  # noqa: S104


def test_serve_refuses_before_starting_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(
        "atalanta.ui.server._run", lambda app, host, port: calls.append((host, port))
    )
    with pytest.raises(BindRefusedError):
        serve(UISettings(), host="0.0.0.0")  # noqa: S104
    assert calls == []
    serve(UISettings(), port=9000)
    assert calls == [("127.0.0.1", 9000)]


def test_non_loopback_bind_allows_its_own_host_header() -> None:
    settings = UISettings(host="0.0.0.0", allow_non_loopback=True)  # noqa: S104
    client = TestClient(create_app(settings), base_url="http://192.168.1.5:8765")
    assert client.get("/", headers={"Host": "192.168.1.5:8765"}).status_code == 400
    named = TestClient(create_app(settings, extra_hosts=("192.168.1.5",)), base_url=BASE)
    assert named.get("/", headers={"Host": "192.168.1.5:8765"}).status_code == 200


def test_csp_has_no_external_sources_and_other_headers() -> None:
    headers = _client().get("/").headers
    csp = headers["content-security-policy"]
    for forbidden in ("http:", "https:", "*"):
        assert forbidden not in csp
    assert "default-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["x-frame-options"] == "DENY"
    assert headers["cache-control"] == "no-store"
    assert "cross-origin-resource-policy" in headers


def test_index_page_loads_no_third_party_assets() -> None:
    body = _client().get("/").text
    assert "http://" not in body
    assert "https://" not in body
    assert "//cdn" not in body


def _with_post(client_app: Any) -> TestClient:
    def act() -> dict[str, bool]:
        return {"done": True}

    client_app.add_api_route("/act", act, methods=["POST"])

    return TestClient(client_app, base_url=BASE)


@pytest.mark.threat("T-36")
def test_post_without_csrf_403() -> None:
    """AC-31: a state-changing request without a valid token is refused."""
    app = create_app(UISettings())
    client = _with_post(app)
    assert client.post("/act").status_code == 403
    assert client.post("/act", headers={"X-CSRF-Token": "forged"}).status_code == 403
    token = app.state.csrf.issue()
    assert client.post("/act", headers={"X-CSRF-Token": token}).json() == {"done": True}
    assert client.post("/act", data={"csrf_token": token}).status_code == 200


def test_token_from_another_app_is_rejected() -> None:
    other = create_app(UISettings()).state.csrf.issue()
    client = _with_post(create_app(UISettings()))
    assert client.post("/act", headers={"X-CSRF-Token": other}).status_code == 403


def test_foreign_origin_refused_even_with_valid_token() -> None:
    app = create_app(UISettings())
    client = _with_post(app)
    headers = {"X-CSRF-Token": app.state.csrf.issue(), "Origin": "https://evil.example"}
    assert client.post("/act", headers=headers).status_code == 403


def test_get_needs_no_token() -> None:
    assert _client().get("/").status_code == 200


def test_signer_tokens() -> None:
    signer = CsrfSigner()
    token = signer.issue()
    assert signer.verify(token)
    assert signer.issue() != token
    assert not signer.verify(None)
    assert not signer.verify("")
    assert not signer.verify("a.b")
    assert not signer.verify(token[:-1] + ("0" if token[-1] != "0" else "1"))
    assert not CsrfSigner().verify(token)


def test_script_tag_rendered_escaped() -> None:
    """AC-31: job or CV text containing <script> renders escaped."""
    app = create_app(UISettings())
    html = app.state.templates.env.from_string("<p>{{ text }}</p>").render(
        text="<script>alert(1)</script>"
    )
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_templates_autoescape_enabled_for_html_files() -> None:
    app = create_app(UISettings())
    assert app.state.templates.env.autoescape("page.html") is True


def test_no_docs_endpoints_exposed() -> None:
    client = _client()
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
