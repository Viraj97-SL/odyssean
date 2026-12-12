"""FR-6, AC-6 (A38): a CAPTCHA frame, a Turnstile stand-in or a 403 stops automation.

Headless Chromium against the localhost mock ATS only. The page stays open, nothing is reloaded
or submitted, and a resume fills only the fields still empty after re-checking the allowlist.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from apply_harness import ats_page, ats_server  # noqa: F401 - fixtures `page` and `server`

from mock_ats import MockAtsServer
from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.botwall import (
    AutomationHalted,
    BotWallMonitor,
    ResumeRefused,
    resume_after_block,
    stop_for_bot_wall,
)
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.guard import ActionGuard
from odyssean.apply.schema.dom_snapshot import register_snapshot_script
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APP = "app-1"
ALLOW = Allowlist([], localhost_harness=True)


@pytest.fixture
def flow(tmp_path: Path) -> Iterator[tuple[HandWrittenFlow, AuditLog]]:
    engine = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
    audit = AuditLog(engine, clock=lambda: NOW)
    handwritten = HandWrittenFlow(engine, audit, clock=lambda: NOW)
    handwritten.start(NewApplication(APP, "job-1", "Northwind", "direct", "greenhouse"))
    handwritten.request_approval(APP)
    handwritten.approve(APP, "a" * 64)
    handwritten.open_browser(APP)
    handwritten.begin_fill(APP)
    yield handwritten, audit
    engine.dispose()


def _monitor() -> BotWallMonitor:
    adapter = default_registry().get("greenhouse")
    assert adapter is not None
    return BotWallMonitor(adapter.captcha_indicators)


def _guard() -> ActionGuard:
    guard = ActionGuard(ALLOW)
    register_snapshot_script(guard)
    return guard


def _load(page: Any, server: MockAtsServer, form: str, monitor: BotWallMonitor) -> Any:
    response = page.goto(server.url_for("hostile", form))
    return monitor.scan_page(page, _guard(), status=response.status)


@pytest.mark.parametrize(
    ("form", "kind"),
    [("h01", "captcha_widget"), ("h02", "captcha_widget"), ("h03", "http_status")],
)
def test_stops_and_leaves_page_open(
    flow: Any, page: Any, server: MockAtsServer, form: str, kind: str
) -> None:
    """AC-6: `blocked_captcha`, an audit event, no further actions, no reload, no submit."""
    handwritten, audit = flow
    monitor = _monitor()
    server.clear()
    wall = _load(page, server, form, monitor)
    assert wall is not None
    assert wall.kind == kind
    assert stop_for_bot_wall(handwritten, APP, wall) is State.BLOCKED_CAPTCHA
    with pytest.raises(AutomationHalted):
        monitor.require_clear()
    assert not page.is_closed()
    form_loads = [e for e in server.events if e.path == f"/hostile/{form}/"]
    assert len(form_loads) == 1  # never reloaded
    assert server.posts() == []
    assert [r.event_type for r in audit.records(APP)].count("captcha_stop") == 1


def test_stops_and_resume_fills_only_empty(flow: Any, page: Any, server: MockAtsServer) -> None:
    """AC-6: resume re-checks the allowlist and fills only the still-empty fields."""
    handwritten, _audit = flow
    monitor = _monitor()
    wall = _load(page, server, "h01", monitor)
    assert wall is not None
    stop_for_bot_wall(handwritten, APP, wall)

    page.fill('[name="name"]', "Typed by the user")  # the user's own typing, after the check
    # The harness reads the values itself; A39 adds the guarded value reader.
    values = page.eval_on_selector_all(
        "input[name], textarea[name]", "els => Object.fromEntries(els.map(e => [e.name, e.value]))"
    )
    with pytest.raises(ResumeRefused):
        resume_after_block(
            handwritten, APP, ALLOW, monitor, "https://evil.example/apply", ["name"], values
        )
    assert handwritten.state_of(APP) is State.BLOCKED_CAPTCHA

    plan = resume_after_block(handwritten, APP, ALLOW, monitor, page.url, ["name", "email"], values)
    assert plan.state is State.FILLING
    assert plan.to_fill == ("email",)
    assert not monitor.halted
    with pytest.raises(ResumeRefused):  # not blocked any more
        resume_after_block(handwritten, APP, ALLOW, monitor, page.url, ["email"], values)
