"""FR-12, AC-12 (A40): select, radio, checkbox group, date and repeated-block filling.

Headless Chromium against the localhost mock ATS (and inline pages with no network use).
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
from odyssean.apply.fill.choice import ChoiceFiller, ChoiceItem, DateItem, resolve_date
from odyssean.apply.fill.engine import FillEngine, FillItem
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.guard import ActionGuard
from odyssean.apply.schema.dom_snapshot import DomSnapshot, register_snapshot_script, take_snapshot
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APP = "app-1"
UNKNOWN_BLOCK = """<form>
<label for="a">Ref name 1</label><input id="a" name="refs[0][name]" type="text">
<label for="b">Ref name 2</label><input id="b" name="refs[1][name]" type="text">
<label for="c">Company 1</label><input id="c" name="employment[0][company]" type="text">
<label for="d">Company 3</label><input id="d" name="employment[2][company]" type="text">
<label for="e">Name</label><input id="e" name="name" type="text">
</form>"""
MONTH_AND_TEXT_DATES = """<form>
<label for="m">Start month</label><input id="m" name="start_month" type="month">
<label for="t">Start</label><input id="t" name="start_text" type="text" placeholder="MM/YYYY">
<label for="u">Other</label><input id="u" name="other_text" type="text" placeholder="Date">
<label for="d">Day</label><input id="d" name="day" type="date">
</form>"""


class Stack:
    def __init__(self, page: Any, flow: HandWrittenFlow, audit: AuditLog) -> None:
        self.page = page
        self.audit = audit
        self.guard = ActionGuard(Allowlist([], localhost_harness=True))
        register_snapshot_script(self.guard)
        self.engine = FillEngine(
            page, self.guard, BotWallMonitor([]), flow=flow, audit=audit, application_id=APP
        )
        self.choices = ChoiceFiller(self.engine)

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


def _statuses(outcomes: list[Any]) -> dict[str, tuple[str, str | None]]:
    return {o.field_id: (o.status, o.reason) for o in outcomes}


def test_select_matches_label_loosely_and_reads_back(stack: Stack, server: MockAtsServer) -> None:
    stack.page.goto(server.url_for("greenhouse", "gh03"))
    sel = "job_application[uk_right_to_work]"
    spons = "job_application[needs_sponsorship]"
    hear = "job_application[hear_about]"
    stack.page.select_option(f'[name="{hear}"]', label="Referral")  # the user's own choice
    outcomes = stack.choices.fill_choices(
        [
            ChoiceItem("rtw", sel, "yes"),
            ChoiceItem("spons", spons, "Maybe"),
            ChoiceItem("hear", hear, "Job board"),
        ],
        stack.snapshot(),
    )
    assert _statuses(outcomes) == {
        "rtw": ("filled", None),
        "spons": ("skipped", "no_matching_option"),
        "hear": ("kept_user_value", "field_not_empty"),
    }
    assert stack.page.input_value(f'[name="{sel}"]') == "Yes"
    assert stack.page.input_value(f'[name="{spons}"]') == ""
    assert stack.page.input_value(f'[name="{hear}"]') == "Referral"
    assert server.posts() == []


def test_radio_group_and_user_choice(stack: Stack, server: MockAtsServer) -> None:
    stack.page.goto(server.url_for("ashby", "ab02"))
    stack.page.check('[name="sponsor"][value="Yes"]')  # the user answered this one already
    outcomes = stack.choices.fill_choices(
        [ChoiceItem("rtw", "right_to_work", "Yes"), ChoiceItem("spons", "sponsor", "No")],
        stack.snapshot(),
    )
    assert _statuses(outcomes) == {
        "rtw": ("filled", None),
        "spons": ("kept_user_value", "already_chosen"),
    }
    assert stack.page.is_checked('[name="right_to_work"][value="Yes"]')
    assert not stack.page.is_checked('[name="right_to_work"][value="No"]')
    assert stack.page.is_checked('[name="sponsor"][value="Yes"]')


def test_checkbox_group_ticks_only_the_requested_options(
    stack: Stack, server: MockAtsServer
) -> None:
    stack.page.goto(server.url_for("greenhouse", "gh04"))
    name = "job_application[areas][]"
    unknown = stack.choices.fill_choices(
        [ChoiceItem("areas", name, ("machine learning", "Quantum"))], stack.snapshot()
    )
    assert _statuses(unknown) == {"areas": ("skipped", "no_matching_option")}
    assert stack.page.locator(f'[name="{name}"]:checked').count() == 0  # nothing half-ticked

    done = stack.choices.fill_choices(
        [ChoiceItem("areas", name, ("machine learning", "mlops"))], stack.snapshot()
    )
    assert _statuses(done) == {"areas": ("filled", None)}
    checked = stack.page.eval_on_selector_all(
        f'[name="{name}"]:checked', "els => els.map(e => e.value)"
    )
    assert checked == ["Machine learning", "MLOps"]


def test_single_checkbox_is_ticked_only_when_asked(stack: Stack, server: MockAtsServer) -> None:
    stack.page.goto(server.url_for("greenhouse", "gh06"))
    name = "job_application[gdpr_consent]"
    off = stack.choices.fill_choices([ChoiceItem("gdpr", name, False)], stack.snapshot())
    assert _statuses(off) == {"gdpr": ("skipped", "not_requested")}
    assert not stack.page.is_checked(f'[name="{name}"]')
    on = stack.choices.fill_choices([ChoiceItem("gdpr", name, True)], stack.snapshot())
    assert _statuses(on) == {"gdpr": ("filled", None)}
    assert stack.page.is_checked(f'[name="{name}"]')


def test_dates_from_month_precision_values(stack: Stack, server: MockAtsServer) -> None:
    stack.page.set_content(MONTH_AND_TEXT_DATES)
    outcomes = stack.choices.fill_dates(
        [
            DateItem("m", "start_month", "2021-03"),
            DateItem("t", "start_text", "2021-03"),
            DateItem("u", "other_text", "2021-03"),  # no format hint: left to the user
            DateItem("d", "day", "2021-03"),  # a month cannot fill a full date field
        ],
        stack.snapshot(),
    )
    assert _statuses(outcomes) == {
        "m": ("filled", None),
        "t": ("filled", None),
        "u": ("skipped", "ambiguous_date"),
        "d": ("skipped", "ambiguous_date"),
    }
    assert stack.page.input_value("#m") == "2021-03"
    assert stack.page.input_value("#t") == "03/2021"
    assert stack.page.input_value("#u") == ""
    assert stack.page.input_value("#d") == ""


def test_full_date_and_recognised_block_are_filled(stack: Stack, server: MockAtsServer) -> None:
    stack.page.goto(server.url_for("greenhouse", "gh05"))
    snap = stack.snapshot()
    base = "job_application[employment][0]"
    text = stack.engine.fill_text([FillItem("c0", f"{base}[company]", "Northwind")], snap)
    dates = stack.choices.fill_dates([DateItem("s0", f"{base}[start]", "2020-03-15")], snap)
    assert _statuses(text + dates) == {"c0": ("filled", None), "s0": ("filled", None)}
    assert stack.page.input_value(f'[name="{base}[start]"]') == "2020-03-15"


def test_unknown_block_left_unfilled_with_flag(stack: Stack, server: MockAtsServer) -> None:
    """AC-12: an unfamiliar repeated block, or a known one with a gap, is never filled."""
    stack.page.set_content(UNKNOWN_BLOCK)
    items = [
        FillItem("r0", "refs[0][name]", "Grace"),
        FillItem("c0", "employment[0][company]", "Northwind"),
        FillItem("c2", "employment[2][company]", "Initech"),
        FillItem("n", "name", "Ada"),
    ]
    outcomes = stack.engine.fill_text(items, stack.snapshot())
    assert _statuses(outcomes) == {
        "r0": ("skipped", "unrecognised_block"),
        "c0": ("skipped", "unrecognised_block"),
        "c2": ("skipped", "unrecognised_block"),
        "n": ("filled", None),
    }
    assert [stack.page.input_value(f"#{i}") for i in "abcde"] == ["", "", "", "", "Ada"]
    flags = [r for r in stack.audit.records(APP) if r.event_type == "flag"]
    assert len(flags) == 3


@pytest.mark.parametrize(
    ("value", "kind", "placeholder", "expected"),
    [
        ("2021-03", "month", "", "2021-03"),
        ("2021-03-09", "month", "", "2021-03"),
        ("2021-03-09", "date", "", "2021-03-09"),
        ("2021-03", "date", "", None),
        ("2021-03", "text", "MM/YYYY", "03/2021"),
        ("2021-03-09", "text", "dd/mm/yyyy", "09/03/2021"),
        ("2021-03", "text", "dd/mm/yyyy", None),
        ("2021-03", "text", "01/02/2003", None),
        ("2021-13", "month", "", None),
        ("March 2021", "month", "", None),
    ],
)
def test_resolve_date(value: str, kind: str, placeholder: str, expected: str | None) -> None:
    from odyssean.apply.schema.dom_snapshot import SnapshotField

    field = SnapshotField.model_validate(
        {
            "index": 0, "tag": "input", "type": kind, "name": "d", "id": "d", "label": "D",
            "group_label": "", "section": "", "aria_label": "", "help": "",
            "placeholder": placeholder, "value": "", "required": False, "disabled": False,
            "read_only": False, "multiple": False, "autocomplete": "", "accept": "",
            "max_length": None, "form_action": None, "reasons": [], "options": [],
        }
    )  # fmt: skip
    assert resolve_date(value, field) == expected
