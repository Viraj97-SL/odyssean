"""FR-12, FR-15, AC-12 (A39): fill through the real input path, read back, never overwrite.

Headless Chromium against the localhost mock ATS only.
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
from odyssean.apply.fill.botwall import AutomationHalted, BotWall, BotWallMonitor
from odyssean.apply.fill.engine import FillEngine, FillItem, read_values
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.guard import ActionGuard
from odyssean.apply.schema.dom_snapshot import DomSnapshot, register_snapshot_script, take_snapshot
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APP = "app-1"


class Stack:
    def __init__(self, page: Any, flow: HandWrittenFlow, audit: AuditLog) -> None:
        self.page = page
        self.flow = flow
        self.audit = audit
        self.guard = ActionGuard(Allowlist([], localhost_harness=True))
        register_snapshot_script(self.guard)
        self.monitor = BotWallMonitor([])
        self.paced = 0

    def engine(self) -> FillEngine:
        return FillEngine(
            self.page,
            self.guard,
            self.monitor,
            flow=self.flow,
            audit=self.audit,
            application_id=APP,
            pace=self._pace,
        )

    def _pace(self) -> None:
        self.paced += 1

    def snapshot(self) -> DomSnapshot:
        return take_snapshot(self.page, self.guard)


@pytest.fixture
def stack(page: Any, tmp_path: Path) -> Iterator[Stack]:
    engine = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
    audit = AuditLog(engine, clock=lambda: NOW)
    flow = HandWrittenFlow(engine, audit, clock=lambda: NOW)
    flow.start(NewApplication(APP, "job-1", "Northwind", "direct", "greenhouse"))
    flow.request_approval(APP)
    flow.approve(APP, "a" * 64)
    flow.open_browser(APP)
    flow.begin_fill(APP)
    yield Stack(page, flow, audit)
    engine.dispose()


def _open(stack: Stack, server: MockAtsServer, form: str) -> DomSnapshot:
    stack.page.goto(server.url_for("hostile", form))
    return stack.snapshot()


def _value(page: Any, selector: str) -> str:
    return str(page.input_value(selector))


def test_controlled_input_that_ignores_value_assignment_is_filled(
    stack: Stack, server: MockAtsServer
) -> None:
    """AC-12: a plain `.value =` is ignored by the page; the engine's input path lands."""
    snapshot = _open(stack, server, "h11")
    stack.page.eval_on_selector("#name", "e => { e.value = 'plain'; }")
    assert _value(stack.page, "#name") == ""  # the trap works on a naive setter

    items = [FillItem("name", "name", "Ada Lovelace"), FillItem("email", "email", "ada@x.org")]
    outcomes = stack.engine().fill_text(items, snapshot)

    assert [o.status for o in outcomes] == ["filled", "filled"]
    assert _value(stack.page, "#name") == "Ada Lovelace"
    assert stack.page.inner_text("#readback") == "Ada Lovelace"  # the page's own state saw it
    assert stack.paced == 2
    assert server.posts() == []


def test_reformatted_value_is_compared_after_normalisation(
    stack: Stack, server: MockAtsServer
) -> None:
    """AC-12: equal after normalisation is ok; a genuine difference is `fill_mismatch`."""
    snapshot = _open(stack, server, "h12")
    items = [
        FillItem("phone", "phone", "07700 900123"),  # becomes +447700900123: different digits
        FillItem("postcode", "postcode", "sw1a 1aa"),  # becomes SW1A1AA: same after folding
    ]
    outcomes = {o.field_id: o.status for o in stack.engine().fill_text(items, snapshot)}
    assert outcomes == {"phone": "fill_mismatch", "postcode": "filled"}
    assert _value(stack.page, "#phone") == "+447700900123"  # left as the page made it
    flags = [r for r in stack.audit.records(APP) if r.event_type == "flag"]
    assert [r.payload["meta"]["status"] for r in flags] == ["fill_mismatch"]


def test_never_overwrites_a_value_the_user_typed(stack: Stack, server: MockAtsServer) -> None:
    snapshot = _open(stack, server, "h11")
    stack.page.fill("#email", "typed@by.user")
    outcomes = stack.engine().fill_text(
        [FillItem("email", "email", "other@x.org"), FillItem("name", "name", "Ada")], snapshot
    )
    assert [(o.field_id, o.status) for o in outcomes] == [
        ("email", "kept_user_value"),
        ("name", "filled"),
    ]
    assert _value(stack.page, "#email") == "typed@by.user"
    assert read_values(stack.page, stack.guard, snapshot) == {
        "name": "Ada",
        "email": "typed@by.user",
    }


def test_filled_fields_are_recorded_so_a_crash_never_refills(
    stack: Stack, server: MockAtsServer
) -> None:
    snapshot = _open(stack, server, "h11")
    stack.engine().fill_text([FillItem("name", "name", "Ada")], snapshot)
    stack.flow.finish_fill(APP)
    assert stack.flow.resume(APP).already_filled == frozenset({"name"})


def test_halted_page_takes_no_more_actions(stack: Stack, server: MockAtsServer) -> None:
    snapshot = _open(stack, server, "h11")
    stack.monitor.scan(status=403, title="", text="", is_present=lambda _s: False)
    assert isinstance(stack.monitor.wall, BotWall)
    with pytest.raises(AutomationHalted):
        stack.engine().fill_text([FillItem("name", "name", "Ada")], snapshot)
    assert _value(stack.page, "#name") == ""


def test_newline_in_a_single_line_value_is_denied_by_the_guard(
    stack: Stack, server: MockAtsServer
) -> None:
    """FR-4: Enter inside a value is a submit key; the guard denies it, nothing is typed."""
    snapshot = _open(stack, server, "h11")
    outcomes = stack.engine().fill_text([FillItem("name", "name", "Ada\nLovelace")], snapshot)
    assert (outcomes[0].status, outcomes[0].reason) == ("denied", "submit_key")
    assert _value(stack.page, "#name") == ""
    assert server.posts() == []
