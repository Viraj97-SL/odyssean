"""Shared rig for the SPEC-006 automatic-mode tests: a throwaway store and a fake page.

No browser and no network. `FakePage` offers only what the automatic-submit step reads or does:
the address, the title and text, selector presence, the fixed snapshot script, value read-back and
the one click. Every click is counted, so a test can prove that nothing was pressed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from odyssean.apply.ack import NOTICE_VERSION, AckStore
from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.approval import approve
from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.base import FillOutcome
from odyssean.apply.flow.auto_submit import SUBMIT_CONTROL_SELECTOR, AutoSubmitRequest
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.hosts import FLOOR_HOSTS
from odyssean.apply.models import ApplicationPlan, FieldPlan
from odyssean.apply.plan_store import save_plan
from odyssean.apply.settings import ApplySettings
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings
from odyssean.profile.models import CandidateProfile, Identity

T0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
FORM_URL = "https://job-boards.greenhouse.io/acme/jobs/1"
CONFIRMATION_URL = "https://job-boards.greenhouse.io/acme/jobs/1/confirmation"
CONFIRMATION_TEXT = "Thank you for applying."
CAPTCHA_SELECTOR = ".g-recaptcha"
FIRST, EMAIL, PHONE = "first_name", "email", "phone"
READY = {"status": "ready", "origin": "profile"}
AUTO = {"approval_mode": "auto", "submit_mode": "auto"}


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


def dom_field(name: str, index: int, *, required: bool, kind: str = "text") -> dict[str, Any]:
    return {
        "index": index, "tag": "input", "type": kind, "name": name, "id": "", "label": name,
        "group_label": "", "section": "", "aria_label": "", "help": "", "placeholder": "",
        "value": "", "required": required, "disabled": False, "read_only": False,
        "multiple": False, "autocomplete": "", "accept": "", "max_length": None,
        "form_action": "submit", "reasons": [], "options": [],
    }  # fmt: skip


class _Control:
    def __init__(self, page: FakePage) -> None:
        self._page = page

    def count(self) -> int:
        return self._page.controls

    def is_visible(self) -> bool:
        return self._page.control_visible

    def is_enabled(self) -> bool:
        return True

    def click(self) -> None:
        self._page.clicks += 1
        self._page.after_click()


class _Input:
    def __init__(self, value: str) -> None:
        self._value = value

    def count(self) -> int:
        return 1

    def input_value(self) -> str:
        return self._value


class FakePage:
    def __init__(self, *, url: str = FORM_URL, confirms: bool = True) -> None:
        self.url = url
        self.text = "Apply for this role"
        self.present: set[str] = set()
        self.fields = [
            dom_field(FIRST, 0, required=True),
            dom_field(EMAIL, 1, required=True, kind="email"),
            dom_field(PHONE, 2, required=False, kind="tel"),
        ]
        self.values = {FIRST: "Ada", EMAIL: "ada@example.test", PHONE: ""}
        self.controls = 1
        self.control_visible = True
        self.confirms = confirms
        self.captcha_after_click = False
        self.clicks = 0

    def after_click(self) -> None:
        if self.captcha_after_click:
            self.present.add(CAPTCHA_SELECTOR)
        elif self.confirms:
            self.url, self.text = CONFIRMATION_URL, CONFIRMATION_TEXT

    def on(self, event: str, handler: Any) -> None:
        return None

    def title(self) -> str:
        return "Application"

    def inner_text(self, selector: str) -> str:
        return self.text

    def query_selector(self, selector: str) -> object | None:
        return object() if selector in self.present else None

    def evaluate(self, expression: str) -> object:
        return {"fields": self.fields, "controls": [], "truncated": False}

    def wait_for_load_state(self, state: str) -> None:
        return None

    def locator(self, selector: str) -> Any:
        if selector == SUBMIT_CONTROL_SELECTOR:
            return _Control(self)
        name = next((n for n in self.values if f'"{n}"' in selector), None)
        return _Input(self.values.get(name or "", ""))


def default_fields() -> list[FieldPlan]:
    return [
        FieldPlan(field_id=FIRST, value="Ada", **READY),
        FieldPlan(field_id=EMAIL, value="ada@example.test", **READY),
        FieldPlan(field_id=PHONE, status="unmapped", origin="user_input"),
    ]


def filled_outcomes(*names: str) -> tuple[FillOutcome, ...]:
    return tuple(FillOutcome(name, "filled") for name in names or (FIRST, EMAIL))


class AutoRig:
    """A store with applications that can be planned, approved and brought to `filled`."""

    def __init__(self, tmp_path: Path) -> None:
        self.engine: Engine = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
        self.clock = Clock()
        self.audit = AuditLog(self.engine, clock=self.clock)
        self.flow = HandWrittenFlow(self.engine, self.audit, clock=self.clock)
        self.profile = CandidateProfile(
            profile_id="p1",
            parse_method="rules",
            source_file_hash="a" * 64,
            identity=Identity(name="Ada Example", email="ada@example.test"),
        )
        self.acks = AckStore(self.engine, clock=self.clock)

    def acknowledge(self) -> None:
        self.acks.acknowledge(NOTICE_VERSION)

    def plan(
        self,
        app: str,
        fields: list[FieldPlan] | None = None,
        *,
        employer: str = "Northwind",
        url: str = FORM_URL,
    ) -> ApplicationPlan:
        self.flow.start(NewApplication(app, f"job-{app}", employer, "direct", "greenhouse"))
        self.flow.request_approval(app)
        plan = ApplicationPlan(
            application_id=app,
            job_id=f"job-{app}",
            ats="greenhouse",
            apply_url=url,
            fields=default_fields() if fields is None else fields,
            state="awaiting_approval",
        )
        save_plan(self.engine, plan, at=self.clock())
        return plan

    def filled(self, app: str, fields: list[FieldPlan] | None = None, **kw: Any) -> None:
        """Planned, approved by the user, opened and filled: waiting at `filled_awaiting_user`."""
        self.plan(app, fields, **kw)
        approve(self.engine, self.audit, app, self.profile, clock=self.clock)
        self.flow.open_browser(app)
        self.flow.begin_fill(app)
        self.flow.finish_fill(app)

    def request(
        self,
        app: str,
        page: FakePage,
        *,
        settings: ApplySettings | None = None,
        outcomes: tuple[FillOutcome, ...] | None = None,
        allowlist: Allowlist | None = None,
        profile: CandidateProfile | None = None,
    ) -> AutoSubmitRequest:
        return AutoSubmitRequest(
            application_id=app,
            engine=self.engine,
            audit=self.audit,
            settings=settings or ApplySettings.model_validate(AUTO),
            profile=profile or self.profile,
            adapter=GreenhouseAdapter(),
            allowlist=allowlist or Allowlist(FLOOR_HOSTS),
            page=page,
            outcomes=filled_outcomes() if outcomes is None else outcomes,
            clock=self.clock,
            sleep=lambda _seconds: None,
            confirm_wait_s=0.0,
        )

    def audit_types(self, app: str | None = None) -> list[str]:
        return [r.event_type for r in self.audit.records(app)]
