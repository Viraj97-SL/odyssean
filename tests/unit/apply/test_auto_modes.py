"""SPEC-006 section 3.1, FR-9 (AC-13, AC-16): the two mode settings and automatic approval.

Both modes default to `manual`, where nothing here does anything. Automatic approval needs the
notice acknowledged, approves only a plan with nothing left for the user, and is audited as an
approval by "auto" carrying the approved-set hash.
"""

from pathlib import Path

import pytest
from auto_rig import AUTO, EMAIL, FIRST, PHONE, READY, AutoRig, default_fields
from pydantic import ValidationError

from odyssean.apply.approval import approved_set_hash
from odyssean.apply.flow.auto_approve import auto_approve
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.modes import (
    AutoModeRefusedError,
    record_mode_changes,
    require_auto_allowed,
)
from odyssean.apply.models import FieldPlan, ProfileFieldCitation, UserAssertedCitation
from odyssean.apply.plan import PlanResult
from odyssean.apply.settings import ApplySettings, load_apply_settings
from odyssean.config.settings import FeatureSettings, Settings
from odyssean.services import apply as service
from odyssean.services.apply_env import ApplyEnvironment

APP = "app-1"
AUTO_SETTINGS = ApplySettings.model_validate(AUTO)


@pytest.fixture
def rig(tmp_path: Path) -> AutoRig:
    made = AutoRig(tmp_path)
    made.acknowledge()
    return made


def _all_ready() -> list[FieldPlan]:
    return [
        FieldPlan(field_id=FIRST, value="Ada", **READY),
        FieldPlan(field_id=EMAIL, value="ada@example.test", **READY),
    ]


# ---- settings ---------------------------------------------------------------------------------


def test_both_modes_default_to_manual(tmp_path: Path) -> None:
    """AC-16: with no config the modes are manual."""
    settings = load_apply_settings(tmp_path / "missing.toml")
    assert (settings.approval_mode, settings.submit_mode) == ("manual", "manual")


def test_modes_are_read_from_the_config_file_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Section 3.1: `apply.submit_mode` is a config-file key; the environment cannot set it."""
    path = tmp_path / "odyssean.toml"
    path.write_text('[apply]\napproval_mode = "auto"\nsubmit_mode = "auto"\n', encoding="utf-8")
    loaded = load_apply_settings(path)
    assert (loaded.approval_mode, loaded.submit_mode) == ("auto", "auto")

    monkeypatch.setenv("ODYSSEAN_APPLY_SUBMIT_MODE", "auto")
    monkeypatch.setenv("ODYSSEAN_APPLY_APPROVAL_MODE", "auto")
    untouched = load_apply_settings(tmp_path / "missing.toml")
    assert (untouched.approval_mode, untouched.submit_mode) == ("manual", "manual")


@pytest.mark.parametrize("key", ["approval_mode", "submit_mode"])
def test_unknown_mode_value_is_rejected(key: str) -> None:
    with pytest.raises(ValidationError):
        ApplySettings.model_validate({key: "always"})


# ---- notice and config-change audit -----------------------------------------------------------


def test_default_modes_write_no_config_change(rig: AutoRig) -> None:
    """AC-16: default settings leave the audit log exactly as before."""
    assert record_mode_changes(rig.audit, ApplySettings()) is False
    assert rig.audit_types() == []


def test_switching_to_auto_is_audited_once_and_switching_back_too(rig: AutoRig) -> None:
    """Section 3.1: the first use of an automatic mode is a `config_change` record."""
    assert record_mode_changes(rig.audit, AUTO_SETTINGS) is True
    assert record_mode_changes(rig.audit, AUTO_SETTINGS) is False
    assert record_mode_changes(rig.audit, ApplySettings()) is True
    changes = [r.payload["meta"] for r in rig.audit.records() if r.event_type == "config_change"]
    assert [c["snapshot"] for c in changes] == [
        AUTO,
        {"approval_mode": "manual", "submit_mode": "manual"},
    ]
    assert changes[0]["changed"] == {
        "approval_mode": ["manual", "auto"],
        "submit_mode": ["manual", "auto"],
    }
    assert rig.audit.verify().ok


def test_auto_mode_needs_the_notice_acknowledged(tmp_path: Path) -> None:
    """Section 3.1: an automatic mode is refused (exit 3) until the notice is accepted."""
    rig = AutoRig(tmp_path)
    with pytest.raises(AutoModeRefusedError) as refused:
        require_auto_allowed(rig.engine, rig.audit, AUTO_SETTINGS)
    assert refused.value.exit_code == 3
    assert rig.audit_types() == []
    require_auto_allowed(rig.engine, rig.audit, ApplySettings())  # manual: nothing to allow

    rig.acknowledge()
    require_auto_allowed(rig.engine, rig.audit, AUTO_SETTINGS)
    assert rig.audit_types() == ["config_change"]


# ---- automatic approval -----------------------------------------------------------------------


def test_complete_plan_is_approved_by_auto_with_the_approved_set_hash(rig: AutoRig) -> None:
    """FR-9: nothing left for the user, so the plan is approved and audited as who: auto."""
    plan = rig.plan(APP, _all_ready())

    decision = auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile)

    assert decision.approved is True
    assert decision.approved_set_hash == approved_set_hash(plan, rig.profile)
    assert rig.flow.state_of(APP) is State.APPROVED
    approvals = [r for r in rig.audit.records(APP) if r.event_type == "approval"]
    assert [r.payload["meta"] for r in approvals] == [
        {"approved_set_hash": decision.approved_set_hash, "who": "auto"}
    ]
    assert rig.audit.verify().ok


def _blank(status: str) -> FieldPlan:
    reason = None if status == "unmapped" else "left for the user"
    return FieldPlan(field_id=PHONE, status=status, origin="user_input", reason=reason)


@pytest.mark.parametrize("status", ["needs_user", "unmapped", "refused"])
def test_plan_with_a_field_for_the_user_stays_awaiting_approval(rig: AutoRig, status: str) -> None:
    """FR-9: any field needing the user keeps the plan in front of the user."""
    rig.plan(APP, [*_all_ready(), _blank(status)])

    decision = auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile)

    assert decision.approved is False
    assert decision.reasons == (f"field_{status}",)
    assert rig.flow.state_of(APP) is State.AWAITING_APPROVAL
    assert "approval" not in rig.audit_types(APP)
    declined = [r for r in rig.audit.records(APP) if r.event_type == "orchestrator_decision"]
    assert declined[0].payload["meta"]["decision"] == "needs_user"


def test_sensitive_field_without_a_fact_is_left_for_the_user(rig: AutoRig) -> None:
    """AC-13: with every mode on auto, an unanswered sensitive field is never approved past."""
    sensitive = FieldPlan(
        field_id="right_to_work",
        status="needs_user",
        origin="user_input",
        rule_id="sensitive:right_to_work",
        reason="right_to_work: no user fact entered; left blank",
    )
    rig.plan(APP, [*_all_ready(), sensitive])
    decision = auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile)
    assert decision.approved is False
    assert rig.flow.state_of(APP) is State.AWAITING_APPROVAL


def test_sensitive_field_from_a_recorded_fact_can_be_approved(rig: AutoRig) -> None:
    """FR-17: the user's recorded fact is the user's answer."""
    fact = FieldPlan(
        field_id="right_to_work",
        status="ready",
        value="Yes",
        origin="user_fact",
        rule_id="sensitive:right_to_work",
        citations=[UserAssertedCitation(fact_id="right_to_work")],
    )
    rig.plan(APP, [*_all_ready(), fact])
    assert auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile).approved


def test_model_written_answer_is_not_approved_without_the_user(rig: AutoRig) -> None:
    """FR-9: only values from the profile or the user are approved unseen; a draft is not."""
    drafted = FieldPlan(
        field_id="why_us",
        status="ready",
        value="Because of the work.",
        origin="llm_answer",
        citations=[ProfileFieldCitation(field_id="role:0")],
    )
    rig.plan(APP, [*_all_ready(), drafted])
    decision = auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile)
    assert (decision.approved, decision.reasons) == (False, ("model_written_answer",))
    assert rig.flow.state_of(APP) is State.AWAITING_APPROVAL


def test_empty_plan_is_not_approved(rig: AutoRig) -> None:
    rig.plan(APP, [])
    assert auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile).reasons == (
        "empty_plan",
    )


def test_manual_approval_mode_approves_nothing_and_writes_nothing(rig: AutoRig) -> None:
    """AC-16: the default leaves a complete plan awaiting the user, with no new record."""
    rig.plan(APP, _all_ready())
    before = rig.audit_types()
    decision = auto_approve(rig.engine, rig.audit, ApplySettings(), APP, rig.profile)
    assert (decision.approved, decision.reasons) == (False, ("manual_mode",))
    assert rig.audit_types() == before
    assert rig.flow.state_of(APP) is State.AWAITING_APPROVAL


def test_auto_approval_refused_without_the_notice(tmp_path: Path) -> None:
    rig = AutoRig(tmp_path)
    rig.plan(APP, _all_ready())
    with pytest.raises(AutoModeRefusedError):
        auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile)
    assert rig.flow.state_of(APP) is State.AWAITING_APPROVAL


def test_already_approved_plan_is_left_alone(rig: AutoRig) -> None:
    rig.plan(APP, _all_ready())
    assert auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile).approved
    again = auto_approve(rig.engine, rig.audit, AUTO_SETTINGS, APP, rig.profile)
    assert (again.approved, again.reasons) == (False, ("not_awaiting_approval",))
    assert rig.audit_types(APP).count("approval") == 1


def test_user_approval_record_is_unchanged(rig: AutoRig) -> None:
    """AC-16: an approval by the user is recorded exactly as before SPEC-006."""
    rig.plan(APP, default_fields())
    rig.flow.approve(APP, "h" * 64)
    approvals = [r for r in rig.audit.records(APP) if r.event_type == "approval"]
    assert approvals[0].payload["meta"] == {"approved_set_hash": "h" * 64}


def test_langgraph_flow_records_an_automatic_approval_the_same_way(rig: AutoRig) -> None:
    """FR-25: both flow implementations record who approved when it was not the user."""
    pytest.importorskip("langgraph", reason="optional extra apply-langgraph not installed")
    from odyssean.apply.flow.langgraph_flow import LangGraphFlow

    rig.plan(APP, _all_ready())
    rig.plan("app-2", _all_ready(), employer="Other")
    flow = LangGraphFlow(rig.engine, rig.audit, clock=rig.clock)
    flow.approve(APP, "h" * 64, who="auto")
    flow.approve("app-2", "h" * 64)
    metas = [r.payload["meta"] for r in rig.audit.records() if r.event_type == "approval"]
    assert metas == [
        {"approved_set_hash": "h" * 64, "who": "auto"},
        {"approved_set_hash": "h" * 64},
    ]


# ---- the service wiring -----------------------------------------------------------------------


def _unused_environment(_settings: Settings, _apply: ApplySettings) -> ApplyEnvironment:
    raise AssertionError("approval never needs the browser environment")


def _context(rig: AutoRig, tmp_path: Path, settings: ApplySettings) -> service.ApplyContext:
    return service.ApplyContext(
        Settings(_env_file=None, data_dir=tmp_path / "data"),
        settings,
        rig.engine,
        _unused_environment,
    )


def test_planning_service_approves_only_in_auto_approval_mode(rig: AutoRig, tmp_path: Path) -> None:
    """Section 3.1, AC-16: `plan_job` hands a new plan to auto approval only when the mode is on."""
    result = PlanResult(rig.plan(APP, _all_ready()))

    manual = service._auto_approval(_context(rig, tmp_path, ApplySettings()), result, rig.profile)
    assert manual is None
    assert rig.flow.state_of(APP) is State.AWAITING_APPROVAL

    auto = service._auto_approval(_context(rig, tmp_path, AUTO_SETTINGS), result, rig.profile)
    assert auto is not None
    assert auto.approved is True
    assert rig.flow.state_of(APP) is State.APPROVED
    blocked = service._auto_approval(
        _context(rig, tmp_path, AUTO_SETTINGS), PlanResult(None), rig.profile
    )
    assert blocked is None  # a plan stopped by a blocker is never approved


def _session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> list[str]:
    """The audit event types after one non-interactive `apply_session` with this config file."""
    (tmp_path / "odyssean.toml").write_text(body, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        features=FeatureSettings(assisted_apply=True),
    )
    with service.apply_session(
        settings,
        _unused_environment,
        interactive=False,
        show=lambda _text: None,
        confirm=lambda: False,
    ) as ctx:
        return [r.event_type for r in ctx.audit.records()]


def test_apply_session_audits_auto_modes_once_and_defaults_not_at_all(
    rig: AutoRig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Section 3.1, AC-16: every apply command records the switch to auto; defaults add nothing."""
    default = _session(tmp_path, monkeypatch, "[apply]\n")
    assert "config_change" not in default

    auto = _session(tmp_path, monkeypatch, '[apply]\nsubmit_mode = "auto"\n')
    assert auto.count("config_change") == 1
    again = _session(tmp_path, monkeypatch, '[apply]\nsubmit_mode = "auto"\n')
    assert again.count("config_change") == 1
