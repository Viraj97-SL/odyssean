"""Open-and-fill for callers that cannot block, such as the UI (SPEC-006 FR-4).

`start_fill` runs `services.apply.run_open_session` (the function the CLI calls) on a worker
thread, because the browser API is bound to the thread that started it and a web request must
return. The browser stays open until the user closes its window, the application leaves
`filled_awaiting_user`, or `MAX_WAIT_SECONDS` passes. One job per application at a time.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from odyssean.apply.flow.machine import State
from odyssean.apply.open import BrowserSession
from odyssean.apply.settings import ApplySettings
from odyssean.config.settings import Settings
from odyssean.services import apply as service
from odyssean.services.apply_env import ApplyEnvironment, Tick, WaitForUser

MAX_WAIT_SECONDS: Final = 1800.0
TICK_SECONDS: Final = 1.0
ERROR_CHARS: Final = 300
_OPENABLE: Final = frozenset(
    {State.APPROVED, State.OPENING, State.FILLING, State.FILLED_AWAITING_USER}
)
logger = logging.getLogger(__name__)

EnvBuilder = Callable[[Settings, ApplySettings, WaitForUser], ApplyEnvironment]


def production_builder(
    settings: Settings, apply_settings: ApplySettings, wait_for_user: WaitForUser
) -> ApplyEnvironment:
    """The real browser and readers, waiting the way this module decides."""
    from odyssean.services.apply_env import production_environment

    return production_environment(settings, apply_settings, wait_for_user=wait_for_user)


@dataclass
class FillJob:
    """One running or finished session. Written by its worker, read by the UI."""

    application_id: str
    finished: threading.Event = field(default_factory=threading.Event)
    opened_state: str | None = None
    fallback_url: str | None = None
    final_state: str | None = None
    error: str | None = None

    @property
    def running(self) -> bool:
        return not self.finished.is_set()


class FillJobs:
    """The sessions of one process, by application id."""

    def __init__(self) -> None:
        self._jobs: dict[str, FillJob] = {}
        self._lock = threading.Lock()

    def get(self, application_id: str) -> FillJob | None:
        with self._lock:
            return self._jobs.get(application_id)

    def claim(self, application_id: str) -> FillJob:
        """A new job for the application, or `ApplyServiceError` while one is running."""
        with self._lock:
            current = self._jobs.get(application_id)
            if current is not None and current.running:
                raise service.ApplyServiceError("the browser is already open for this application")
            job = FillJob(application_id)
            self._jobs[application_id] = job
            return job


def _page_closed(session: BrowserSession) -> bool:
    probe = getattr(session.page, "is_closed", None)
    return bool(probe()) if callable(probe) else False


def _wait_until_done(session: BrowserSession, tick: Tick) -> None:
    """Observe the page until the user closes the window or the time limit passes."""
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    while time.monotonic() < deadline and not _page_closed(session):
        tick()
        time.sleep(TICK_SECONDS)


def _run(job: FillJob, settings: Settings, build: EnvBuilder) -> None:
    def opened(state: State, fallback: str | None) -> None:
        job.opened_state, job.fallback_url = state.value, fallback

    try:
        with service.apply_session(
            settings,
            lambda s, a: build(s, a, _wait_until_done),
            interactive=False,
            show=lambda _text: None,
            confirm=lambda: False,
        ) as ctx:
            report = service.run_open_session(ctx, job.application_id, fill=True, on_opened=opened)
        job.final_state = report.final_state
    except Exception as error:  # noqa: BLE001 - thread boundary: recorded for the UI and logged
        job.error = f"{type(error).__name__}: {error}"[:ERROR_CHARS]
        logger.warning("fill session ended with an error: %s", type(error).__name__)
    finally:
        job.finished.set()


def start_fill(
    jobs: FillJobs,
    ctx: service.ApplyContext,
    application_id: str,
    *,
    build: EnvBuilder = production_builder,
) -> FillJob:
    """Check the application can be opened now, then open and fill it on a worker thread."""
    state = State(service.application_status(ctx, application_id).application.state)
    if state not in _OPENABLE:
        raise service.ApplyServiceError(
            f"the application is {state.value}; only an approved one can be opened"
        )
    job = jobs.claim(application_id)
    worker = threading.Thread(
        target=_run,
        args=(job, ctx.settings, build),
        name=f"fill-{application_id[:16]}",
        daemon=True,
    )
    worker.start()
    return job
