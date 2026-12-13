"""FR-14, NFR-3 (AC-14; A42): drift ends in `unsupported_form` or `job_closed` with the manual link.

Headless Chromium against the localhost mock ATS only. Each stop fills nothing further, posts
nothing and involves no LLM (there is no model client anywhere in the detection path).
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from apply_harness import ats_page, ats_server  # noqa: F401 - fixtures `page` and `server`

import odyssean.apply.fill.unsupported as unsupported_module
from mock_ats import MockAtsServer
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.botwall import AutomationHalted, BotWallMonitor
from odyssean.apply.fill.engine import FillEngine, FillItem
from odyssean.apply.fill.unsupported import (
    assess_rescan,
    inspect_page,
    stop_unsupported,
)
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.guard import ActionGuard
from odyssean.apply.schema.dom_snapshot import register_snapshot_script, take_snapshot
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APP = "app-1"
APPLY_URL = "https://boards.greenhouse.io/example/jobs/1"
ALLOW = Allowlist([], localhost_harness=True)

UNMAPPED_FORM = """<form>
<label for="a">Full name *</label><input id="a" name="name" type="text" required>
<label for="b">Email *</label><input id="b" name="email" type="email" required>
<label for="c">Phone *</label><input id="c" name="phone" type="tel" required>
<label for="d">Favourite colour *</label><input id="d" name="colour" type="text" required>
<label for="e">Spirit animal *</label><input id="e" name="animal" type="text" required>
</form>"""
CONDITIONAL_BASE = """<form>
<label for="a">Full name *</label><input id="a" name="name" type="text" required>
<label for="b">Email *</label><input id="b" name="email" type="email" required>
<div id="slot"></div></form>"""
REVEAL = """document.getElementById('slot').innerHTML =
  '<label for="z">{label} *</label><input id="z" name="{name}" type="text" required>';"""


@pytest.fixture
def flow(tmp_path: Path) -> Iterator[HandWrittenFlow]:
    engine = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
    audit = AuditLog(engine, clock=lambda: NOW)
    handwritten = HandWrittenFlow(engine, audit, clock=lambda: NOW)
    handwritten.start(NewApplication(APP, "job-1", "Northwind", "direct", "greenhouse"))
    handwritten.request_approval(APP)
    handwritten.approve(APP, "a" * 64)
    handwritten.open_browser(APP)
    yield handwritten
    engine.dispose()


def _guard() -> ActionGuard:
    guard = ActionGuard(ALLOW)
    register_snapshot_script(guard)
    return guard


@pytest.mark.parametrize(
    ("form", "state", "reason"),
    [
        ("h13", State.JOB_CLOSED, "job_closed"),
        ("h14", State.UNSUPPORTED_FORM, "login_wall"),
        ("h15", State.UNSUPPORTED_FORM, "unknown_structure"),
    ],
)
def test_hostile_pages_stop_with_manual_link(
    flow: HandWrittenFlow, page: Any, server: MockAtsServer, form: str, state: State, reason: str
) -> None:
    """AC-14: closed banner, login wall and unknown layout each stop with the manual link."""
    server.clear()
    page.goto(server.url_for("hostile", form))
    guard, monitor = _guard(), BotWallMonitor([])
    verdict = inspect_page(page, guard)
    assert verdict is not None
    assert (verdict.state, verdict.reason) == (state, reason)

    fallback = stop_unsupported(flow, APP, verdict, apply_url=APPLY_URL, monitor=monitor)

    assert (fallback.state, fallback.apply_url) == (state, APPLY_URL)
    assert flow.state_of(APP) is state
    assert monitor.halted
    assert server.posts() == []


def test_nothing_is_filled_after_detection(
    flow: HandWrittenFlow, page: Any, server: MockAtsServer
) -> None:
    """AC-14: once stopped, the fill engine refuses to act and the page stays empty."""
    page.goto(server.url_for("hostile", "h14"))
    guard, monitor = _guard(), BotWallMonitor([])
    verdict = inspect_page(page, guard)
    assert verdict is not None
    stop_unsupported(flow, APP, verdict, apply_url=APPLY_URL, monitor=monitor)
    snapshot = take_snapshot(page, guard)

    engine = FillEngine(page, guard, monitor)
    with pytest.raises(AutomationHalted):
        engine.fill_text([FillItem("email", "login_email", "ada@example.org")], snapshot)

    assert page.input_value('[name="login_email"]') == ""


def test_supported_form_is_not_stopped(page: Any, server: MockAtsServer) -> None:
    """A recognised Greenhouse stand-in form passes every check."""
    page.goto(server.url_for("greenhouse", "gh01"))
    assert inspect_page(page, _guard()) is None


def test_required_fields_unmapped_above_threshold(flow: HandWrittenFlow, page: Any) -> None:
    """AC-14: 2 of 5 required fields (40%) unmapped is above the 30% default."""
    page.set_content(UNMAPPED_FORM)
    verdict = inspect_page(page, _guard())
    assert verdict is not None
    assert (verdict.state, verdict.reason) == (State.UNSUPPORTED_FORM, "required_unmapped")
    assert inspect_page(page, _guard(), threshold=0.5) is None  # the threshold is the knob
    stop_unsupported(flow, APP, verdict, apply_url=APPLY_URL)
    assert flow.state_of(APP) is State.UNSUPPORTED_FORM


def test_conditional_unrecognised_field_stops_on_rescan(flow: HandWrittenFlow, page: Any) -> None:
    """Edge case: a field revealed after a fill is rescanned; an unrecognised one stops."""
    guard = _guard()
    page.set_content(CONDITIONAL_BASE)
    before = take_snapshot(page, guard)
    page.evaluate(REVEAL.format(label="Zorp level", name="zorp"))
    after = take_snapshot(page, guard)
    verdict = assess_rescan(before, after)
    assert verdict is not None
    assert (verdict.state, verdict.reason) == (
        State.UNSUPPORTED_FORM,
        "conditional_fields_unrecognised",
    )


def test_conditional_recognised_field_continues(page: Any) -> None:
    guard = _guard()
    page.set_content(CONDITIONAL_BASE)
    before = take_snapshot(page, guard)
    page.evaluate(REVEAL.format(label="Phone", name="phone"))
    assert assess_rescan(before, take_snapshot(page, guard)) is None
    assert assess_rescan(before, before) is None


def test_detection_path_has_no_llm_or_browser_agent() -> None:
    """FR-14: no model client is imported by the detector; its inputs are snapshot and phrases."""
    source = Path(unsupported_module.__file__).read_text(encoding="utf-8")
    assert "odyssean.llm" not in source
    assert "privacy.llm" not in source
    assert "answers" not in source
