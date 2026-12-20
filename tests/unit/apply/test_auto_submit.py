"""SPEC-006 section 3.1 (FR-17, FR-18, FR-19; AC-13, AC-14, AC-16): the automatic-submit step.

Default settings press nothing and write nothing. With `submit_mode = "auto"` the one click
happens only when every check passes; each refusal is audited and leaves the form to the user.
"""

from pathlib import Path
from typing import Any

import pytest
from auto_rig import (
    AUTO,
    CAPTCHA_SELECTOR,
    EMAIL,
    FIRST,
    PHONE,
    READY,
    AutoRig,
    FakePage,
    default_fields,
    dom_field,
    filled_outcomes,
)

from odyssean.apply.allowlist import Allowlist
from odyssean.apply.caps import AUTO_SUBMIT_EVENT, CapGuard, CapRefusalError
from odyssean.apply.fill.base import FillOutcome
from odyssean.apply.flow.auto_submit import auto_submit
from odyssean.apply.flow.machine import State
from odyssean.apply.models import FieldPlan, UserAssertedCitation
from odyssean.apply.settings import ApplySettings

APP = "app-1"
RIGHT_TO_WORK = "right_to_work"


@pytest.fixture
def rig(tmp_path: Path) -> AutoRig:
    made = AutoRig(tmp_path)
    made.acknowledge()
    return made


def _settings(**kw: object) -> ApplySettings:
    return ApplySettings.model_validate({**AUTO, **kw})


def _refusal_reasons(rig: AutoRig, app: str = APP) -> list[str]:
    return [
        r.payload["meta"]["reason"]
        for r in rig.audit.records(app)
        if r.event_type == "refusal" and r.payload["meta"].get("action") == "auto_submit"
    ]


def _assert_refused(rig: AutoRig, page: FakePage, result: Any, reason: str) -> None:
    assert result.submitted is False
    assert result.reason == reason
    assert page.clicks == 0
    assert _refusal_reasons(rig) == [reason]
    assert rig.audit.verify().ok


def test_default_manual_mode_clicks_nothing_and_writes_nothing(rig: AutoRig) -> None:
    """AC-16: with `submit_mode` unset the step is inert: no click, no record, same state."""
    rig.filled(APP)
    before = rig.audit_types()
    page = FakePage()

    result = auto_submit(rig.request(APP, page, settings=ApplySettings()))

    assert (result.submitted, result.reason) == (False, "manual_mode")
    assert page.clicks == 0
    assert rig.audit_types() == before
    assert rig.flow.state_of(APP) is State.FILLED_AWAITING_USER


def test_auto_submit_clicks_once_and_reaches_confirmed_with_audit_trail(rig: AutoRig) -> None:
    """Section 3.1, FR-19: one click, `confirmed`, and decision, click and evidence records."""
    rig.filled(APP)
    page = FakePage()

    result = auto_submit(rig.request(APP, page))

    assert result.submitted is True
    assert result.state is State.CONFIRMED
    assert page.clicks == 1
    records = rig.audit.records(APP)
    decision = next(r for r in records if r.event_type == "orchestrator_decision")
    assert decision.payload["meta"]["action"] == "auto_submit"
    assert decision.payload["meta"]["who"] == "auto"
    assert len(decision.payload["meta"]["approved_set_hash"]) == 64
    flags = [r.payload["meta"].get("flag") for r in records if r.event_type == "flag"]
    assert flags.count("auto_submit_click") == 1
    types = [r.event_type for r in records]
    assert types.index("orchestrator_decision") < types.index("confirmation_evidence")
    assert types[-1] == "final_status"
    assert rig.audit.verify().ok


def test_no_confirmation_seen_ends_submit_unconfirmed(rig: AutoRig) -> None:
    """Section 3.1: a click with no confirmation evidence is `submit_unconfirmed`, never more."""
    rig.filled(APP)
    page = FakePage(confirms=False)

    result = auto_submit(rig.request(APP, page))

    assert result.submitted is True
    assert result.state is State.SUBMIT_UNCONFIRMED
    assert page.clicks == 1
    assert rig.audit.verify().ok


def test_refused_until_the_notice_is_acknowledged(tmp_path: Path) -> None:
    """Section 3.1: automatic mode needs the responsible-use notice accepted first."""
    rig = AutoRig(tmp_path)  # no acknowledgement
    rig.filled(APP)
    page = FakePage()
    _assert_refused(rig, page, auto_submit(rig.request(APP, page)), "notice_not_acknowledged")


def test_first_use_of_auto_mode_is_audited_as_a_config_change(rig: AutoRig) -> None:
    """Section 3.1: switching to automatic mode is itself in the audit log, once."""
    rig.filled(APP)
    auto_submit(rig.request(APP, FakePage()))
    changes = [r for r in rig.audit.records() if r.event_type == "config_change"]
    assert len(changes) == 1
    assert changes[0].payload["meta"]["snapshot"] == AUTO


@pytest.mark.parametrize("marker", ["widget", "phrase"])
def test_challenge_present_never_submits_and_hands_over(rig: AutoRig, marker: str) -> None:
    """FR-15: a CAPTCHA or challenge page means `blocked_captcha`, no click, and no retry."""
    rig.filled(APP)
    page = FakePage()
    if marker == "widget":
        page.present.add(CAPTCHA_SELECTOR)
    else:
        page.text = "Please verify you are human to continue"

    result = auto_submit(rig.request(APP, page))

    _assert_refused(rig, page, result, "challenge")
    assert result.state is State.BLOCKED_CAPTCHA
    assert rig.audit_types(APP).count("captcha_stop") == 1


def test_challenge_after_the_click_stops_without_a_second_click(rig: AutoRig) -> None:
    """FR-15: a challenge raised by the click goes to the user; the click is never repeated."""
    rig.filled(APP)
    page = FakePage()
    page.captcha_after_click = True

    result = auto_submit(rig.request(APP, page))

    assert result.submitted is True
    assert result.state is State.BLOCKED_CAPTCHA
    assert result.reason == "challenge_after_click"
    assert page.clicks == 1
    assert rig.audit_types(APP).count("captcha_stop") == 1


def _sensitive_blank() -> FieldPlan:
    return FieldPlan(
        field_id=RIGHT_TO_WORK,
        status="needs_user",
        origin="user_input",
        rule_id=f"sensitive:{RIGHT_TO_WORK}",
        reason="right_to_work: no user fact entered; left blank",
    )


def test_unanswered_sensitive_question_never_submits(rig: AutoRig) -> None:
    """AC-13, FR-17: a sensitive field with no recorded fact is left to the user; no submit."""
    rig.filled(APP, [*default_fields(), _sensitive_blank()])
    page = FakePage()
    _assert_refused(rig, page, auto_submit(rig.request(APP, page)), "sensitive_unanswered")
    assert rig.flow.state_of(APP) is State.FILLED_AWAITING_USER


def test_model_chosen_sensitive_answer_never_submits(rig: AutoRig) -> None:
    """FR-17: a sensitive answer that did not come from a recorded fact blocks the submit."""
    chosen = FieldPlan(
        field_id=RIGHT_TO_WORK,
        status="ready",
        value="Yes",
        origin="llm_answer",
        rule_id=f"sensitive:{RIGHT_TO_WORK}",
        citations=[UserAssertedCitation(fact_id=RIGHT_TO_WORK)],
    )
    rig.filled(APP, [*default_fields(), chosen])
    page = FakePage()
    outcomes = filled_outcomes(FIRST, EMAIL, RIGHT_TO_WORK)
    result = auto_submit(rig.request(APP, page, outcomes=outcomes))
    _assert_refused(rig, page, result, "sensitive_model_answer")


def test_sensitive_answer_from_a_recorded_fact_may_be_submitted(rig: AutoRig) -> None:
    """FR-17: the user's own recorded fact is an answer; it does not block."""
    fact = FieldPlan(
        field_id=RIGHT_TO_WORK,
        status="ready",
        value="Yes",
        origin="user_fact",
        rule_id=f"sensitive:{RIGHT_TO_WORK}",
        citations=[UserAssertedCitation(fact_id=RIGHT_TO_WORK)],
    )
    rig.filled(APP, [*default_fields(), fact])
    page = FakePage()
    outcomes = filled_outcomes(FIRST, EMAIL, RIGHT_TO_WORK)
    assert auto_submit(rig.request(APP, page, outcomes=outcomes)).state is State.CONFIRMED


def test_required_field_with_no_approved_value_never_submits(rig: AutoRig) -> None:
    """Section 3.1: a required field the plan has no value for stays empty, so no submit."""
    rig.filled(APP)
    page = FakePage()
    page.fields.append(dom_field("cover_note", 3, required=True))
    _assert_refused(rig, page, auto_submit(rig.request(APP, page)), "required_field_empty")


def test_required_field_empty_on_the_page_never_submits(rig: AutoRig) -> None:
    """Section 3.1: the page is read back; an empty required field blocks the submit."""
    rig.filled(APP)
    page = FakePage()
    page.values[EMAIL] = "  "
    _assert_refused(rig, page, auto_submit(rig.request(APP, page)), "required_field_empty")


@pytest.mark.parametrize("status", ["fill_mismatch", "kept_user_value", "skipped", "denied"])
def test_approved_value_not_on_the_page_never_submits(rig: AutoRig, status: str) -> None:
    """Section 3.1: every approved value must have been filled and read back as typed."""
    rig.filled(APP)
    page = FakePage()
    outcomes = (FillOutcome(FIRST, "filled"), FillOutcome(EMAIL, status))  # type: ignore[arg-type]
    result = auto_submit(rig.request(APP, page, outcomes=outcomes))
    _assert_refused(rig, page, result, "approved_value_not_filled")


def test_reopened_session_with_nothing_filled_never_submits(rig: AutoRig) -> None:
    """A crash-recovered page was reloaded and typed into by nobody: nothing to submit."""
    rig.filled(APP)
    page = FakePage()
    _assert_refused(
        rig, page, auto_submit(rig.request(APP, page, outcomes=())), "approved_value_not_filled"
    )


def test_host_not_allowlisted_never_submits(rig: AutoRig) -> None:
    """Section 3.1: the page must be on the allowlist at the moment of the click."""
    rig.filled(APP)
    page = FakePage(url="https://careers.example.org/acme/jobs/1")
    _assert_refused(rig, page, auto_submit(rig.request(APP, page)), "host_not_allowlisted")


def test_apply_link_off_the_allowlist_never_submits(rig: AutoRig) -> None:
    rig.filled(APP)
    page = FakePage()
    request = rig.request(APP, page, allowlist=Allowlist(["jobs.lever.co"]))
    _assert_refused(rig, page, auto_submit(request), "host_not_allowlisted")


@pytest.mark.parametrize(
    "url", ["https://www.linkedin.com/jobs/view/1", "https://uk.indeed.com/viewjob?jk=1"]
)
def test_linkedin_and_indeed_never_submit(rig: AutoRig, url: str) -> None:
    """Section 3 non-goals: LinkedIn and Indeed stay refused in every mode."""
    rig.filled(APP, url=url)
    page = FakePage(url=url)
    _assert_refused(rig, page, auto_submit(rig.request(APP, page)), "blocked_site")


def test_changed_profile_after_approval_never_submits(rig: AutoRig) -> None:
    """FR-20 of SPEC-003 still holds: a stale approval is no approval."""
    rig.filled(APP)
    page = FakePage()
    changed = rig.profile.model_copy(update={"summary": "A different summary."})
    result = auto_submit(rig.request(APP, page, profile=changed))
    _assert_refused(rig, page, result, "not_approved")


def test_wrong_state_never_submits(rig: AutoRig) -> None:
    rig.plan(APP)
    page = FakePage()
    _assert_refused(rig, page, auto_submit(rig.request(APP, page)), "not_filled")


@pytest.mark.parametrize(("controls", "visible"), [(0, True), (2, True), (1, False)])
def test_missing_or_ambiguous_submit_control_never_clicks(
    rig: AutoRig, controls: int, visible: bool
) -> None:
    """Exactly one visible submit control, or the form is left to the user."""
    rig.filled(APP)
    page = FakePage()
    page.controls, page.control_visible = controls, visible
    _assert_refused(rig, page, auto_submit(rig.request(APP, page)), "submit_control_not_unique")


def _submit(rig: AutoRig, app: str, employer: str, settings: ApplySettings) -> Any:
    rig.filled(app, employer=employer)
    return auto_submit(rig.request(app, FakePage(), settings=settings))


def test_daily_cap_counts_automatic_submissions(rig: AutoRig) -> None:
    """AC-14, FR-18: automatic submissions count towards the daily cap, which then refuses."""
    settings = _settings(daily_cap=2, submit_min_interval_s=1)
    for n, employer in enumerate(["Alpha", "Beta"]):
        assert _submit(rig, f"app-{n}", employer, settings).state is State.CONFIRMED
        rig.clock.advance(minutes=10)
    rig.filled("app-9", employer="Gamma")
    page = FakePage()

    result = auto_submit(rig.request("app-9", page, settings=settings))

    assert (result.submitted, result.reason) == (False, "cap:daily_cap")
    assert page.clicks == 0
    assert _refusal_reasons(rig, "app-9") == ["cap:daily_cap"]
    rig.clock.advance(days=1)
    assert auto_submit(rig.request("app-9", page, settings=settings)).state is State.CONFIRMED


def test_employer_cooldown_refuses_a_second_automatic_submission(rig: AutoRig) -> None:
    """FR-18: the per-employer cooldown holds for automatic submissions."""
    settings = _settings(submit_min_interval_s=1)
    assert _submit(rig, "app-a", "Northwind Ltd", settings).state is State.CONFIRMED
    rig.clock.advance(days=2)
    rig.filled("app-b", employer="northwind")
    page = FakePage()
    result = auto_submit(rig.request("app-b", page, settings=settings))
    assert (result.submitted, result.reason) == (False, "cap:employer_cooldown")
    assert page.clicks == 0


def test_rate_limit_spaces_automatic_submissions(rig: AutoRig) -> None:
    """FR-18: two automatic submissions closer than the minimum interval are refused."""
    settings = _settings(submit_min_interval_s=60)
    assert _submit(rig, "app-a", "Alpha", settings).state is State.CONFIRMED
    rig.clock.advance(seconds=30)
    rig.filled("app-b", employer="Beta")
    page = FakePage()
    result = auto_submit(rig.request("app-b", page, settings=settings))
    assert (result.submitted, result.reason) == (False, "cap:submit_rate_limit")
    rig.clock.advance(seconds=31)
    assert auto_submit(rig.request("app-b", page, settings=settings)).state is State.CONFIRMED


def test_an_application_is_never_submitted_twice(rig: AutoRig) -> None:
    """One automatic click per application, ever: a recorded attempt blocks another."""
    rig.filled(APP)
    guard = CapGuard(rig.engine, _settings(), clock=rig.clock)
    guard.record_auto_submission(APP)
    with pytest.raises(CapRefusalError) as refused:
        guard.check_can_submit(APP)
    assert refused.value.cap == "already_submitted"
    assert refused.value.exit_code == 3
    assert AUTO_SUBMIT_EVENT == "auto_submit"


def test_sixth_application_in_a_day_is_refused_in_auto_mode(rig: AutoRig) -> None:
    """AC-14: with `submit_mode: auto` the default cap of five still refuses the sixth open."""
    settings = _settings()
    guard = CapGuard(rig.engine, settings, clock=rig.clock)
    for n in range(5):
        app = f"app-{n}"
        rig.plan(app, employer=f"Employer {n}")
        rig.flow.approve(app, "h" * 64)
        guard.check_can_open(app)
        rig.flow.open_browser(app)
        rig.flow.begin_fill(app)
        rig.flow.finish_fill(app)
        rig.flow.conclude(app, State.CONFIRMED, "ok")
        rig.clock.advance(minutes=30)
    rig.plan("app-6", employer="Employer 6")
    rig.flow.approve("app-6", "h" * 64)
    with pytest.raises(CapRefusalError) as refused:
        guard.check_can_open("app-6")
    assert refused.value.cap == "daily_cap"


def test_optional_unmapped_field_does_not_block(rig: AutoRig) -> None:
    """Only required and sensitive gaps block: an optional blank field is not a reason."""
    fields = [
        FieldPlan(field_id=FIRST, value="Ada", **READY),
        FieldPlan(field_id=EMAIL, value="ada@example.test", **READY),
        FieldPlan(field_id=PHONE, status="needs_user", origin="user_input", reason="blank"),
    ]
    rig.filled(APP, fields)
    assert auto_submit(rig.request(APP, FakePage())).state is State.CONFIRMED
