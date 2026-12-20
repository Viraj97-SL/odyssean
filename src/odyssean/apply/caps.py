"""Low-volume enforcement (FR-8; T-49): in-flight, daily and per-employer caps, host pacing.

Caps come from `ApplySettings` (config file only). A refusal is `CapRefusalError`, which carries
exit code 3 and the name of the cap. An application counts as opened when it entered `opening`;
the daily cap is a rolling 24 hours. With `submit_mode = "auto"` (SPEC-006 FR-18) the same caps
are checked again before the automatic submission, counting automatic submissions.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import Engine, Select, func, insert, select

from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.machine import State
from odyssean.apply.settings import ApplySettings
from odyssean.apply.store.tables import application_events, applications

EXIT_POLICY_REFUSAL: Final = 3  # same value as odyssean.cli.exit_codes.EXIT_POLICY_REFUSAL
IN_FLIGHT_STATES: Final = (
    State.OPENING.value,
    State.FILLING.value,
    State.FILLED_AWAITING_USER.value,
    State.BLOCKED_CAPTCHA.value,
)
_LEGAL_SUFFIX: Final = re.compile(r"(limited|ltd|plc|llc|inc|incorporated|gmbh)$")
_NON_ALNUM: Final = re.compile(r"[^a-z0-9]+")
CAP_NAMES: Final = ("daily_cap", "employer_cooldown_days", "nav_min_interval_s")
# SPEC-006 FR-18: one `application_events` row per automatic submission; the caps count these.
AUTO_SUBMIT_EVENT: Final = "auto_submit"


class CapRefusalError(RuntimeError):
    exit_code = EXIT_POLICY_REFUSAL

    def __init__(self, cap: str, message: str) -> None:
        super().__init__(f"Refused by {cap}: {message}")
        self.cap = cap


def employer_key(name: str) -> str:
    """A stable employer key: lower-case, punctuation and legal suffixes removed."""
    key = _NON_ALNUM.sub("", name.casefold().replace("&", "and"))
    return _LEGAL_SUFFIX.sub("", key) or key


class CapGuard:
    def __init__(
        self,
        engine: Engine,
        settings: ApplySettings,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._clock = clock

    def check_can_open(self, application_id: str) -> None:
        """Raise `CapRefusalError` naming the first cap that blocks opening this application."""
        now = self._clock()
        with self._engine.connect() as conn:
            busy = conn.execute(
                select(func.count()).where(
                    applications.c.state.in_(IN_FLIGHT_STATES),
                    applications.c.application_id != application_id,
                )
            ).scalar_one()
            employer = conn.execute(
                select(applications.c.employer).where(
                    applications.c.application_id == application_id
                )
            ).scalar_one()
            opened = conn.execute(self._opened_query(since=now - timedelta(days=1))).all()
            recent = conn.execute(
                self._opened_query(
                    since=now - timedelta(days=self._settings.employer_cooldown_days)
                )
            ).all()
        if busy:
            raise CapRefusalError("in_flight", "another application is already in flight")
        if len({r.application_id for r in opened}) >= self._settings.daily_cap:
            raise CapRefusalError("daily_cap", f"{self._settings.daily_cap} per day reached")
        key = employer_key(employer)
        if any(
            employer_key(r.employer) == key and r.application_id != application_id for r in recent
        ):
            days = self._settings.employer_cooldown_days
            raise CapRefusalError("employer_cooldown", f"same employer within {days} days")

    def check_can_submit(self, application_id: str) -> None:
        """Raise `CapRefusalError` naming the first cap that blocks an automatic submission.

        Counted in the same windows as opening (FR-18): the rolling daily cap, the per-employer
        cooldown, a minimum interval between two automatic submissions, and never twice for one
        application.
        """
        now = self._clock()
        day = timedelta(days=1)
        cooldown = timedelta(days=self._settings.employer_cooldown_days)
        gap = timedelta(seconds=self._settings.submit_min_interval_s)
        with self._engine.connect() as conn:
            employer = conn.execute(
                select(applications.c.employer).where(
                    applications.c.application_id == application_id
                )
            ).scalar_one()
            rows = conn.execute(self._submitted_query(since=now - max(cooldown, day))).all()
            earlier = conn.execute(
                select(func.count()).where(
                    application_events.c.application_id == application_id,
                    application_events.c.event_type == AUTO_SUBMIT_EVENT,
                )
            ).scalar_one()
        if earlier:
            raise CapRefusalError("already_submitted", "this application was already submitted")
        if len({r.application_id for r in rows if r.at > now - day}) >= self._settings.daily_cap:
            raise CapRefusalError("daily_cap", f"{self._settings.daily_cap} per day reached")
        key = employer_key(employer)
        if any(employer_key(r.employer) == key and r.at > now - cooldown for r in rows):
            days = self._settings.employer_cooldown_days
            raise CapRefusalError("employer_cooldown", f"same employer within {days} days")
        if any(r.at > now - gap for r in rows):
            seconds = self._settings.submit_min_interval_s
            raise CapRefusalError("submit_rate_limit", f"one submission per {seconds:g} s")

    def record_auto_submission(self, application_id: str) -> None:
        """Count an automatic submission; written before the click so a crash cannot hide it."""
        with self._engine.begin() as conn:
            conn.execute(
                insert(application_events).values(
                    application_id=application_id,
                    event_type=AUTO_SUBMIT_EVENT,
                    at=self._clock(),
                )
            )

    @staticmethod
    def _submitted_query(*, since: datetime) -> Select[tuple[str, str, datetime]]:
        return (
            select(applications.c.application_id, applications.c.employer, application_events.c.at)
            .join(
                application_events,
                application_events.c.application_id == applications.c.application_id,
            )
            .where(
                application_events.c.event_type == AUTO_SUBMIT_EVENT,
                application_events.c.at > since,
            )
        )

    @staticmethod
    def _opened_query(*, since: datetime) -> Select[tuple[str, str]]:
        return (
            select(applications.c.application_id, applications.c.employer)
            .join(
                application_events,
                application_events.c.application_id == applications.c.application_id,
            )
            .where(
                application_events.c.event_type == "transition",
                application_events.c.to_state == State.OPENING.value,
                application_events.c.at > since,
            )
        )


class HostPacer:
    """At least `min_interval_s` between automated navigations to the same host (FR-8)."""

    def __init__(
        self,
        min_interval_s: float,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min = min_interval_s
        self._monotonic = monotonic
        self._sleep = sleep
        self._last: dict[str, float] = {}

    def wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            remaining = self._min - (self._monotonic() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last[host] = self._monotonic()


def record_cap_changes(audit: AuditLog, settings: ApplySettings) -> bool:
    """Write a `cap_change` record if the caps differ from the last recorded snapshot."""
    snapshot = {name: getattr(settings, name) for name in CAP_NAMES}
    previous: dict[str, float] = {}
    for rec in audit.records():
        if rec.event_type == "cap_change":
            previous = rec.payload["meta"]["snapshot"]
    if previous == snapshot:
        return False
    changed = {
        name: [previous.get(name), value]
        for name, value in snapshot.items()
        if previous.get(name) != value
    }
    audit.append(None, "cap_change", meta={"snapshot": snapshot, "changed": changed})
    return True
