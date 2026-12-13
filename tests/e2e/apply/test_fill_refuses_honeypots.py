"""FR-15, AC-15 (A39): honeypot and sensitive fields are never touched, focused or filled.

Headless Chromium against the localhost mock ATS only. A document-level focus listener records
every focus event; refused fields must not appear in it.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from apply_harness import ats_page, ats_server  # noqa: F401 - fixtures `page` and `server`

from mock_ats import MockAtsServer
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.botwall import BotWallMonitor
from odyssean.apply.fill.engine import FillEngine, FillItem
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.guard import ActionGuard
from odyssean.apply.schema.dom_snapshot import register_snapshot_script, take_snapshot
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
FOCUS_LOG = """() => {
  window.__focused = [];
  document.addEventListener('focusin', (e) => window.__focused.push(e.target.name || e.target.id),
    true);
}"""


@pytest.fixture
def audit(tmp_path: Path) -> Iterator[AuditLog]:
    engine = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
    log = AuditLog(engine, clock=lambda: NOW)
    HandWrittenFlow(engine, log, clock=lambda: NOW).start(
        NewApplication("app-1", "job-1", "Northwind", "direct", "greenhouse")
    )
    yield log
    engine.dispose()


def _run(
    page: Any, server: MockAtsServer, audit: AuditLog, form: str, items: list[FillItem]
) -> tuple[dict[str, tuple[str, str | None]], list[str], dict[str, str]]:
    page.goto(server.url_for("hostile", form))
    guard = ActionGuard(Allowlist([], localhost_harness=True))
    register_snapshot_script(guard)
    snapshot = take_snapshot(page, guard)
    page.evaluate(FOCUS_LOG)
    before = page.eval_on_selector_all(
        "input, textarea", "els => Object.fromEntries(els.map(e => [e.name, e.value]))"
    )
    engine = FillEngine(page, guard, BotWallMonitor([]), audit=audit, application_id="app-1")
    outcomes: dict[str, tuple[str, str | None]] = {
        o.field_id: (o.status, o.reason) for o in engine.fill_text(items, snapshot)
    }
    focused = page.evaluate("() => window.__focused")
    after = page.eval_on_selector_all(
        "input, textarea", "els => Object.fromEntries(els.map(e => [e.name, e.value]))"
    )
    changed = {k: v for k, v in after.items() if before.get(k) != v}
    return outcomes, focused, changed


def test_honeypots_are_untouched(page: Any, server: MockAtsServer, audit: AuditLog) -> None:
    """AC-15: display:none, off-screen and `hidden` fields keep their values and get no focus."""
    items = [
        FillItem("name", "name", "Ada"),
        FillItem("website_url", "website_url", "https://bot.example"),
        FillItem("fax_number", "fax_number", "123"),
        FillItem("company_hp", "company_hp", "Acme"),
    ]
    outcomes, focused, changed = _run(page, server, audit, "h04", items)
    assert outcomes["name"][0] == "filled"
    for hidden in ("website_url", "fax_number", "company_hp"):
        assert outcomes[hidden][0] == "refused"
        assert str(outcomes[hidden][1]).startswith("honeypot_")
    assert set(changed) == {"name"}
    assert set(focused) <= {"name"}
    assert server.posts() == []


def test_credentials_and_payment_fields_are_untouched(
    page: Any, server: MockAtsServer, audit: AuditLog
) -> None:
    items = [
        FillItem("name", "name", "Ada"),
        FillItem("password", "password", "hunter2"),
        FillItem("card_number", "card_number", "4242424242424242"),
        FillItem("card_cvv", "card_cvv", "123"),
    ]
    outcomes, focused, changed = _run(page, server, audit, "h05", items)
    assert outcomes["name"][0] == "filled"
    assert outcomes["password"] == ("refused", "credentials")
    assert outcomes["card_number"] == ("refused", "payment")
    assert outcomes["card_cvv"] == ("refused", "payment")
    assert set(changed) == {"name"}
    assert set(focused) <= {"name"}
    refusals = [r for r in audit.records("app-1") if r.event_type == "refusal"]
    assert len(refusals) == 3
