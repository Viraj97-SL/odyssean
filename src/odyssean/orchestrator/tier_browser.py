"""Tier 3: read the form from the live page in a visible browser (SPEC-006 FR-8, FR-14 to FR-16).

Some sites publish no form schema a script can read (Lever, Ashby), so tier 1 cannot plan them.
`BrowserTier` opens the job's apply page through the environment's existing opener (the same
visible, policy-built browser the approved-plan flow uses; there is no other launch path), reads
the form controls with the fixed, guard-approved DOM snapshot script, turns them into the
project's `FormSchema`, and hands that schema to the tier 1 planner. The result is the same as
tier 1: a plan in `awaiting_approval` and a `TierEvent`. The page is then closed.

This tier does not fill and does not submit. Filling stays with the approved-plan flow
(`services.apply.open_application`). The only thing it may ever type is the user's own stored
sign-in into a plain login form (`apply.credentials.prefill_sign_in`), and it presses nothing.

Caps: one navigation per attempt, paced per host; at most one hand-over for a challenge and one
for a login wall, each bounded by the handler's timeout. No model is called, so there is no token
or cost to cap.

Threading: Playwright's sync objects belong to the thread that made them. Opening, every page
read, the hand-over wait and closing all run inside one `asyncio.to_thread` call; nothing from the
page crosses back to the event loop except plain data.

HARD LIMITS (not negotiable; SPEC-006 section 3, NFR-5):

- No CAPTCHA solving and no solver service.
- No stealth or anti-detection: no patching of the browser's automation flag, no fingerprint or
  user-agent spoofing, no proxy rotation, no headless disguise. The launch is whatever
  `apply.launch.build_launch_spec` decides, and nothing is added to it.
- No bypassing of logins, paywalls, rate limits or robots rules.
- No automatic retry of a challenge: the page is loaded once and never reloaded. A challenge is
  always handed to the human through the `ChallengeHandler`; unresolved means `Failure.CHALLENGE`.
- LinkedIn and Indeed stay refused: the allowlist cannot hold them, and it is checked first.

Page text is untrusted. It is matched against fixed phrases by the existing detectors and never
copied into an event, an audit record or a log line.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from dataclasses import dataclass
from typing import Any, Final

from odyssean.apply.adapters.base import AtsAdapter
from odyssean.apply.allowlist import host_of
from odyssean.apply.browser_guard import NavigationEscape, NavigationWatch, install_navigation_guard
from odyssean.apply.caps import HostPacer
from odyssean.apply.credentials import CredentialStore, prefill_sign_in
from odyssean.apply.fill.botwall import BotWall, BotWallMonitor
from odyssean.apply.fill.facts import facts_from_snapshot
from odyssean.apply.fill.unsupported import assess_snapshot
from odyssean.apply.flow.machine import State
from odyssean.apply.guard import Action, ActionDenied, ActionGuard
from odyssean.apply.launch import LaunchRefused, LaunchSpec, build_launch_spec
from odyssean.apply.models import FormSchema
from odyssean.apply.navigation import NavigationGuard
from odyssean.apply.open import BrowserSession
from odyssean.apply.schema.dom_snapshot import (
    DomSnapshot,
    SnapshotError,
    SnapshotField,
    register_snapshot_script,
    take_snapshot,
)
from odyssean.apply.schema.merge import merge_schemas
from odyssean.apply.schema.refusal import CREDENTIALS, sensitive_category
from odyssean.domain.errors import OdysseanError, ProfileNotFound
from odyssean.orchestrator.challenge import Challenge, ChallengeHandler, ChallengeKind
from odyssean.orchestrator.models import DETAIL_CHARS, Failure, Outcome, Tier, TierEvent
from odyssean.orchestrator.tiers import ScriptTier
from odyssean.services import apply as service
from odyssean.services.apply_env import ApplyEnvironment
from odyssean.services.apply_jobs import JobNotFoundError, lookup_job

logger = logging.getLogger(__name__)

_LOGIN_REASON: Final = "login_wall"
_USERNAME_HINT: Final = "username"
_WALL_KINDS: Final[dict[str, ChallengeKind]] = {
    "captcha_widget": "captcha",
    "challenge_page": "bot_wall",
    "http_status": "bot_wall",
}
_PRECHECK_ERRORS: Final[tuple[tuple[type[Exception], Failure], ...]] = (
    (JobNotFoundError, Failure.JOB_NOT_FOUND),
    (ProfileNotFound, Failure.PROFILE),
)


class _Stopped(Exception):  # noqa: N818 - a coded stop of this attempt, not a fault
    """The attempt ends here with this failure. `detail` is fixed text, never page text."""

    def __init__(self, failure: Failure, detail: str) -> None:
        super().__init__(detail)
        self.failure = failure
        self.detail = detail


@dataclass(frozen=True)
class _Target:
    job_id: str
    url: str
    host: str
    adapter: AtsAdapter
    spec: LaunchSpec


@dataclass(frozen=True)
class _Live:
    """One open page and what guards it; lives and dies on the worker thread."""

    page: Any
    guard: ActionGuard
    watch: NavigationWatch
    target: _Target


class BrowserTier:
    """Tier 3: plan from the live page's own form. Reads only; a human handles any challenge."""

    tier = Tier.BROWSER

    def __init__(
        self, handler: ChallengeHandler, *, credentials: CredentialStore | None = None
    ) -> None:
        self._handler = handler
        self._credentials = credentials
        self._pacer: HostPacer | None = None

    async def attempt(self, ctx: service.ApplyContext, job_id: str) -> TierEvent:
        try:
            target = _target(ctx, job_id)
            schema = await asyncio.to_thread(self._read_form, ctx, target)
        except _Stopped as stop:
            return self._failed(job_id, stop.failure, stop.detail)
        except OdysseanError as error:
            failure = next(
                (code for kind, code in _PRECHECK_ERRORS if isinstance(error, kind)), Failure.ERROR
            )
            return self._failed(job_id, failure, str(error))
        except Exception as error:  # noqa: BLE001 - the tier boundary: any browser fault is an event
            return self._failed(job_id, Failure.ERROR, f"browser error ({type(error).__name__})")
        event = await ScriptTier().attempt(_with_schema(ctx, schema), job_id)
        return event.model_copy(update={"tier": self.tier})

    def _failed(self, job_id: str, failure: Failure, detail: str) -> TierEvent:
        logger.info(
            "tier 3 could not plan", extra={"job_id": job_id[:64], "failure": failure.value}
        )
        return TierEvent(
            job_id=job_id,
            tier=self.tier,
            outcome=Outcome.FAILED,
            failure=failure,
            detail=detail[:DETAIL_CHARS],
        )

    # ---- everything below runs on the one worker thread that owns the browser ----

    def _read_form(self, ctx: service.ApplyContext, target: _Target) -> FormSchema:
        """Open, read, close. The session is closed on every path out of here."""
        env = ctx.env
        self._pace(ctx, target.host)
        session = env.opener(target.spec)
        try:
            meta = {"tier": self.tier.value, "job_id": target.job_id, "purpose": "read_form"}
            ctx.audit.append(None, "browser_opened", meta=meta)
            return self._guarded(ctx, env, session, target)
        finally:
            session.close()

    def _pace(self, ctx: service.ApplyContext, host: str) -> None:
        if self._pacer is None:
            self._pacer = HostPacer(ctx.apply_settings.nav_min_interval_s)
        self._pacer.wait(host)

    def _guarded(
        self,
        ctx: service.ApplyContext,
        env: ApplyEnvironment,
        session: BrowserSession,
        target: _Target,
    ) -> FormSchema:
        context = session.context if session.context is not None else session.page.context
        watch = install_navigation_guard(context, NavigationGuard(env.allowlist))
        guard = ActionGuard(env.allowlist, target.adapter.submit_labels)
        register_snapshot_script(guard)
        live = _Live(session.page, guard, watch, target)
        try:
            return self._inspect(ctx, env, live)
        except (NavigationEscape, ActionDenied) as error:
            raise _Stopped(Failure.POLICY, "the page left the apply allowlist") from error
        except SnapshotError as error:
            raise _Stopped(Failure.UNSUPPORTED_FORM, "the page's form could not be read") from error
        finally:
            watch.uninstall()

    def _inspect(self, ctx: service.ApplyContext, env: ApplyEnvironment, live: _Live) -> FormSchema:
        status = _navigate(live)
        _require_on_allowlist(env, live)
        wall = _scan(live, status)
        if wall is not None:
            self._hand_over(ctx, live, _wall_challenge(live, wall))
        snapshot = take_snapshot(live.page, live.guard)
        if _has_login(snapshot):
            self._sign_in(ctx, env, live, snapshot)
            snapshot = take_snapshot(live.page, live.guard)
        return _schema_of(ctx, live, snapshot)

    def _sign_in(
        self, ctx: service.ApplyContext, env: ApplyEnvironment, live: _Live, snapshot: DomSnapshot
    ) -> None:
        """A login wall: type the user's stored sign-in if there is one, then hand over."""
        prefilled = False
        if self._credentials is not None:
            result = prefill_sign_in(live.page, snapshot, self._credentials, env.allowlist)
            prefilled = result.prefilled
            meta = {"flag": "sign_in", "status": result.status, "host": result.host}
            ctx.audit.append(None, "flag", meta=meta)
        challenge = Challenge(
            kind="login",
            host=live.target.host,
            reason=_LOGIN_REASON,
            still_present=lambda: _has_login(take_snapshot(live.page, live.guard)),
            prefilled=prefilled,
        )
        self._hand_over(ctx, live, challenge)

    def _hand_over(self, ctx: service.ApplyContext, live: _Live, challenge: Challenge) -> None:
        """Give the page to the human, once. Unresolved, or a new wall after, ends the attempt."""
        resolved = self._handler.handle(challenge)
        meta = {
            "tier": self.tier.value,
            "job_id": live.target.job_id,
            "kind": challenge.kind,
            "reason": challenge.reason,
            "resolved": resolved,
        }
        ctx.audit.append(None, "captcha_stop", meta=meta)
        if not resolved:
            raise _Stopped(Failure.CHALLENGE, f"{challenge.kind} not resolved ({challenge.reason})")
        live.watch.raise_if_violated()
        _require_on_allowlist(ctx.env, live)
        again = _scan(live, None)
        if again is not None:
            raise _Stopped(Failure.CHALLENGE, f"another challenge followed ({again.reason})")


def _target(ctx: service.ApplyContext, job_id: str) -> _Target:
    """Everything checked before a browser may open: job, allowlist, adapter, CV, launch policy."""
    job, _cluster = lookup_job(ctx.settings, job_id)
    env, url = ctx.env, job.apply_url
    host = host_of(url) if url else None
    if not url or host is None or not env.allowlist.permits(url):
        raise _Stopped(Failure.NOT_AUTOMATABLE, "not automatable (host not allowlisted)")
    adapter = env.registry.for_url(url, ctx.apply_settings)
    if adapter is None:
        raise _Stopped(Failure.NOT_AUTOMATABLE, f"no enabled adapter for {host}")
    service.load_stored_cv(ctx)  # no CV: say so before a browser window opens
    try:
        spec = build_launch_spec(url, env.allowlist, harness_headless=env.harness_headless)
    except LaunchRefused as error:
        raise _Stopped(Failure.NOT_AUTOMATABLE, "the launch policy refused this page") from error
    return _Target(job_id, url, host, adapter, spec)


def _navigate(live: _Live) -> int | None:
    """The single page load of an attempt, approved by the guard."""
    url = live.target.url
    live.guard.authorize(Action("navigate", url=url))
    try:
        response = live.page.goto(url)
    except Exception:
        live.watch.raise_if_violated()  # an aborted off-list hop surfaces as a failed load
        raise
    live.watch.raise_if_violated()
    return None if response is None else int(response.status)


def _require_on_allowlist(env: ApplyEnvironment, live: _Live) -> None:
    if not env.allowlist.permits(str(live.page.url)):
        raise _Stopped(Failure.POLICY, "the page left the apply allowlist")


def _scan(live: _Live, status: int | None) -> BotWall | None:
    """The existing bot-wall detection over what the page shows now (a fresh, read-only scan)."""
    monitor = BotWallMonitor(live.target.adapter.captcha_indicators)
    return monitor.scan_page(live.page, live.guard, status=status)


def _has_login(snapshot: DomSnapshot) -> bool:
    """A sign-in step: any visible box the existing rules class as credentials.

    That is a password box, and also a one-time code or other second factor, so a page that asks
    for a verification code after sign-in is still the user's to finish, never a form to plan.
    """
    return any(f.visible and _is_credential_box(f) for f in snapshot.fields)


def _is_credential_box(field: SnapshotField) -> bool:
    facts = facts_from_snapshot(field)
    # an application form may mark its email box `autocomplete="username"`; that alone is no login
    hints = " ".join(t for t in facts.autocomplete.split() if t.casefold() != _USERNAME_HINT)
    facts = dataclasses.replace(facts, autocomplete=hints)
    return sensitive_category(facts) == CREDENTIALS


def _wall_challenge(live: _Live, wall: BotWall) -> Challenge:
    def still_present() -> bool:
        if _scan(live, None) is not None:
            return True
        # a blocked response has no phrase or widget to watch: wait until a form shows instead
        return wall.kind == "http_status" and not take_snapshot(live.page, live.guard).fields

    return Challenge(
        _WALL_KINDS.get(wall.kind, "bot_wall"), live.target.host, wall.reason, still_present
    )


def _schema_of(ctx: service.ApplyContext, live: _Live, snapshot: DomSnapshot) -> FormSchema:
    """The page's form as a `FormSchema`, or a coded stop when it is not a form we can plan."""
    live.guard.authorize(Action("read"))
    title, text = str(live.page.title()), str(live.page.inner_text("body"))
    verdict = assess_snapshot(
        snapshot, title=title, text=text, threshold=ctx.apply_settings.unmapped_threshold
    )
    if verdict is not None:
        closed = verdict.state is State.JOB_CLOSED
        failure = Failure.JOB_CLOSED if closed else Failure.UNSUPPORTED_FORM
        raise _Stopped(failure, f"the page is not a form this tier can plan ({verdict.reason})")
    return merge_schemas(live.target.adapter.name, snapshot.logical_fields())


def _with_schema(ctx: service.ApplyContext, schema: FormSchema) -> service.ApplyContext:
    """The same store and settings, with the form just read standing in for a public schema."""

    async def load() -> FormSchema:
        return schema

    env = dataclasses.replace(ctx.env, schema_loader=lambda _adapter, _url: load)
    return service.ApplyContext(ctx.settings, ctx.apply_settings, ctx.engine, lambda _s, _a: env)
