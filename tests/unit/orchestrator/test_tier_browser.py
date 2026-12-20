"""SPEC-006 FR-8, FR-14, FR-15, FR-16 (AC-11, AC-12): tier 3 over a fake visible browser.

No real browser, no network, no model: the opener hands back a fake page whose "screens" the test
scripts, the stores are throwaway SQLite files and the CV is a synthetic profile. What a real
Chromium does with the same calls is not covered here.
"""

import ast
import importlib.util
import io
import logging
import sys
import threading
import tokenize
from pathlib import Path
from typing import Any

import pytest
from browser_rig import (
    CAPTCHA,
    CAPTCHA_SCREEN,
    FORM,
    FORM_FIELDS,
    HOST,
    LEVER_URL,
    LOGIN_SCREEN,
    PASSWORD,
    ROOT,
    USERNAME,
    FakeOpener,
    FakePage,
    Screen,
    application_ids,
    assert_closed,
    context,
    field_row,
    tier_with,
)

from odyssean.apply.allowlist import Allowlist
from odyssean.apply.flow.machine import State
from odyssean.apply.plan_store import load_plan
from odyssean.orchestrator import tier_browser
from odyssean.orchestrator.challenge import Challenge, HumanHandover
from odyssean.orchestrator.models import Failure, Outcome, Tier, TierEvent
from odyssean.orchestrator.supervisor import RunRequest, Supervisor
from odyssean.orchestrator.tier_browser import BrowserTier
from odyssean.orchestrator.tiers import ApplyTier, ScriptTier

# ---- fields read and planned -----------------------------------------------------------------


async def test_the_form_is_read_from_the_live_page_and_planned_like_tier_one(
    tmp_path: Path,
) -> None:
    """FR-8: DOM fields become a plan in awaiting_approval; same event shape as tier 1."""
    page = FakePage(FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, handler = tier_with(page)

    event = await tier.attempt(ctx, "j1")

    assert isinstance(event, TierEvent)
    assert (event.tier, event.outcome, event.failure) == (Tier.BROWSER, Outcome.PLANNED, None)
    assert application_ids(ctx) == [event.application_id]
    plan = load_plan(ctx.engine, str(event.application_id))
    assert plan.state == "awaiting_approval"
    assert ctx.flow().state_of(plan.application_id) is State.AWAITING_APPROVAL
    assert (plan.ats, str(plan.apply_url)) == ("lever", LEVER_URL)
    assert [f.field_id for f in plan.fields] == [
        "name", "email", "phone", "resume", "comments", "website_hp",
    ]  # fmt: skip
    by_id = {f.field_id: f for f in plan.fields}
    assert by_id["email"].status == "ready"
    assert by_id["website_hp"].status == "refused"  # a hidden field is never planned
    assert handler.seen == []
    assert_closed(opener)


async def test_the_browser_is_the_existing_visible_one_and_nothing_is_filled_or_submitted(
    tmp_path: Path,
) -> None:
    """FR-8, AC-16: one headed launch through the env opener, one load, reads only."""
    page = FakePage(FORM)
    opener = FakeOpener(page)
    tier, _handler = tier_with(page)

    await tier.attempt(context(tmp_path, opener), "j1")

    (spec,) = opener.specs
    assert (spec.start_url, spec.headless) == (LEVER_URL, False)
    assert page.calls.count("goto") == 1
    assert set(page.calls) <= {"goto", "title", "inner_text", "query_selector", "evaluate", "on"}
    assert page.typed == {}


async def test_open_read_and_close_all_happen_on_one_worker_thread(tmp_path: Path) -> None:
    """Playwright sync objects are thread-bound: never the event-loop thread, never two threads."""
    page = FakePage(CAPTCHA_SCREEN, FORM)
    opener = FakeOpener(page)
    tier, handler = tier_with(page, human_acts=True)

    event = await tier.attempt(context(tmp_path, opener), "j1")

    assert event.outcome is Outcome.PLANNED
    used = opener.threads | page.threads | handler.threads
    assert len(used) == 1
    assert threading.get_ident() not in used


async def test_it_satisfies_the_tier_protocol_and_finishes_what_tier_one_could_not(
    tmp_path: Path,
) -> None:
    """FR-8, FR-9: tier 1 reports no_form_schema for Lever; the supervisor escalates to tier 3."""
    page = FakePage(FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    browser: ApplyTier = tier_with(page)[0]

    report = await Supervisor(ctx, tiers=[ScriptTier(), browser]).run(RunRequest(job_ids=["j1"]))

    task = report.tasks[0]
    assert (task.status, task.tier, task.attempts) == ("awaiting_approval", Tier.BROWSER, 2)
    assert task.application_id in application_ids(ctx)
    assert_closed(opener)


# ---- challenges ------------------------------------------------------------------------------


async def test_a_challenge_resolved_by_the_human_lets_the_same_attempt_continue(
    tmp_path: Path,
) -> None:
    """FR-15 (AC-12): hand over once, the user solves it, the same page is read; no reload."""
    page = FakePage(CAPTCHA_SCREEN, FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, handler = tier_with(page, human_acts=True)

    event = await tier.attempt(ctx, "j1")

    assert event.outcome is Outcome.PLANNED
    (challenge,) = handler.seen
    assert (challenge.kind, challenge.host) == ("captcha", HOST)
    assert challenge.reason == f"captcha_widget:{CAPTCHA}"
    assert page.calls.count("goto") == 1
    stops = [r for r in ctx.audit.records() if r.event_type == "captcha_stop"]
    assert [r.payload["meta"]["resolved"] for r in stops] == [True]
    assert_closed(opener)


async def test_an_unresolved_challenge_fails_with_challenge_and_plans_nothing(
    tmp_path: Path,
) -> None:
    """FR-15 (AC-12): the user did not solve it: Failure.CHALLENGE, no retry, no application."""
    page = FakePage(CAPTCHA_SCREEN, FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, handler = tier_with(page, human_acts=False)

    event = await tier.attempt(ctx, "j1")

    assert (event.tier, event.outcome, event.failure) == (
        Tier.BROWSER,
        Outcome.FAILED,
        Failure.CHALLENGE,
    )
    assert len(handler.seen) == 1
    assert page.calls.count("goto") == 1
    assert application_ids(ctx) == []
    stops = [r for r in ctx.audit.records() if r.event_type == "captcha_stop"]
    assert [r.payload["meta"]["resolved"] for r in stops] == [False]
    assert_closed(opener)


async def test_the_shipped_hand_over_waits_for_the_human_then_the_tier_continues(
    tmp_path: Path,
) -> None:
    """FR-15, FR-16: with the real `HumanHandover`, the user is told and the wait ends."""
    page = FakePage(CAPTCHA_SCREEN, FORM)
    opener = FakeOpener(page)
    said: list[str] = []
    clock = [0.0]

    def sleep(seconds: float) -> None:  # the human solves it during the first wait
        clock[0] += seconds
        page.advance()

    handler = HumanHandover(
        said.append, timeout_s=30, poll_s=1, monotonic=lambda: clock[0], sleep=sleep
    )

    event = await BrowserTier(handler).attempt(context(tmp_path, opener), "j1")

    assert event.outcome is Outcome.PLANNED
    assert len(said) == 1
    assert HOST in said[0]
    assert_closed(opener)


async def test_the_shipped_hand_over_times_out_into_a_challenge_failure(tmp_path: Path) -> None:
    page = FakePage(CAPTCHA_SCREEN)
    opener = FakeOpener(page)
    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    handler = HumanHandover(
        lambda _m: None, timeout_s=3, poll_s=1, monotonic=lambda: clock[0], sleep=sleep
    )

    event = await BrowserTier(handler).attempt(context(tmp_path, opener), "j1")

    assert event.failure is Failure.CHALLENGE
    assert page.calls.count("goto") == 1
    assert_closed(opener)


@pytest.mark.parametrize(
    ("screen", "kind"),
    [
        (Screen(fields=[], title="Just a moment"), "bot_wall"),
        (Screen(fields=[], status=429), "bot_wall"),
        (Screen(fields=[], status=403), "bot_wall"),
    ],
)
async def test_bot_walls_and_blocked_responses_are_handed_over_too(
    tmp_path: Path, screen: Screen, kind: str
) -> None:
    """FR-15: a challenge page or a 403/429 is never waited out or reloaded by the tier."""
    page = FakePage(screen, FORM)
    opener = FakeOpener(page)
    tier, handler = tier_with(page, human_acts=False)

    event = await tier.attempt(context(tmp_path, opener), "j1")

    assert event.failure is Failure.CHALLENGE
    assert [c.kind for c in handler.seen] == [kind]
    assert page.calls.count("goto") == 1
    assert_closed(opener)


class _ClaimsResolved:
    """A handler that says the challenge is gone whatever the page shows."""

    def __init__(self) -> None:
        self.calls = 0

    def handle(self, challenge: Challenge) -> bool:
        self.calls += 1
        return True


async def test_a_challenge_still_on_the_page_after_the_hand_over_is_not_handed_over_again(
    tmp_path: Path,
) -> None:
    """No automatic retry: the tier re-checks the page itself, and one hand-over is the limit."""
    page = FakePage(CAPTCHA_SCREEN)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    handler = _ClaimsResolved()

    event = await BrowserTier(handler).attempt(ctx, "j1")

    assert event.failure is Failure.CHALLENGE
    assert "another challenge" in event.detail
    assert handler.calls == 1
    assert page.calls.count("goto") == 1
    assert application_ids(ctx) == []
    assert_closed(opener)


async def test_the_supervisor_hands_an_unresolved_challenge_to_the_user(tmp_path: Path) -> None:
    """FR-15 (AC-12): the analyser never retries or escalates a challenge from tier 3."""
    page = FakePage(CAPTCHA_SCREEN)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, _handler = tier_with(page)

    report = await Supervisor(ctx, tiers=[tier]).run(RunRequest(job_ids=["j1"]))

    assert report.tasks[0].status == "needs_you"
    assert len(opener.specs) == 1


# ---- refusals before a browser opens ---------------------------------------------------------


@pytest.mark.parametrize(
    "apply_url",
    [
        "https://careers.example.test/apply/1",
        "https://www.linkedin.com/jobs/view/1",
        "https://uk.indeed.com/viewjob?jk=1",
        "http://jobs.lever.co/acme/1/apply",
    ],
)
async def test_a_host_that_is_not_allowlisted_is_not_automatable_and_no_browser_opens(
    tmp_path: Path, apply_url: str
) -> None:
    """FR-8, section 3: the allowlist is checked first; LinkedIn and Indeed stay refused."""
    page = FakePage(FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener, apply_url=apply_url)
    tier, _handler = tier_with(page)

    event = await tier.attempt(ctx, "j1")

    assert (event.outcome, event.failure) == (Outcome.FAILED, Failure.NOT_AUTOMATABLE)
    assert opener.specs == []
    assert page.calls == []
    assert application_ids(ctx) == []


def test_linkedin_and_indeed_cannot_even_be_put_on_the_allowlist() -> None:
    for host in ("www.linkedin.com", "uk.indeed.com"):
        with pytest.raises(ValueError, match="hard-blocked"):
            Allowlist([host])


async def test_a_missing_job_and_a_missing_cv_are_reported_without_opening_a_browser(
    tmp_path: Path,
) -> None:
    page = FakePage(FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener, with_cv=False)
    tier, _handler = tier_with(page)

    missing = await tier.attempt(ctx, "nope")
    no_cv = await tier.attempt(ctx, "j1")

    assert (missing.failure, no_cv.failure) == (Failure.JOB_NOT_FOUND, Failure.PROFILE)
    assert opener.specs == []


# ---- the browser is closed on every path -----------------------------------------------------


async def test_a_page_that_fails_to_load_is_an_error_event_and_the_browser_is_closed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    page = FakePage(FORM, goto_error=TimeoutError("navigation to PAGE-SECRET timed out"))
    opener = FakeOpener(page)
    tier, _handler = tier_with(page)

    event = await tier.attempt(context(tmp_path, opener), "j1")

    assert (event.outcome, event.failure) == (Outcome.FAILED, Failure.ERROR)
    assert "TimeoutError" in event.detail
    assert "PAGE-SECRET" not in event.detail + caplog.text
    assert_closed(opener)


async def test_a_browser_that_cannot_start_is_an_error_event(tmp_path: Path) -> None:
    page = FakePage(FORM)
    opener = FakeOpener(page, error=OSError("no display"))
    ctx = context(tmp_path, opener)
    tier, _handler = tier_with(page)

    event = await tier.attempt(ctx, "j1")

    assert event.failure is Failure.ERROR
    assert (opener.closes, opener.open_now) == (0, 0)  # nothing was opened, nothing leaks
    assert application_ids(ctx) == []


async def test_a_page_that_lands_off_the_allowlist_stops_and_is_closed(tmp_path: Path) -> None:
    page = FakePage(Screen(url="https://elsewhere.example.test/form"))
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, _handler = tier_with(page)

    event = await tier.attempt(ctx, "j1")

    assert event.failure is Failure.POLICY
    assert "evaluate" not in page.calls  # the foreign page's form is never read
    assert application_ids(ctx) == []
    assert_closed(opener)


@pytest.mark.parametrize(
    ("screen", "failure"),
    [
        (Screen(text="This position is closed."), Failure.JOB_CLOSED),
        (Screen(fields=[]), Failure.UNSUPPORTED_FORM),
        (Screen(fields=[{"not": "a snapshot field"}]), Failure.UNSUPPORTED_FORM),
    ],
)
async def test_a_page_that_is_not_a_plannable_form_is_reported_and_closed(
    tmp_path: Path, screen: Screen, failure: Failure
) -> None:
    page = FakePage(screen)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, _handler = tier_with(page)

    event = await tier.attempt(ctx, "j1")

    assert (event.outcome, event.failure) == (Outcome.FAILED, failure)
    assert application_ids(ctx) == []
    assert_closed(opener)


# ---- sign-in ---------------------------------------------------------------------------------


def _credentials() -> Any:
    from odyssean.apply.credentials import InMemoryCredentialStore, SiteCredential

    store = InMemoryCredentialStore()
    store.put(HOST, SiteCredential(username=USERNAME, password=PASSWORD))
    return store


async def test_a_login_wall_is_prefilled_from_the_users_store_then_handed_to_the_user(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """FR-14 (AC-11): the stored sign-in is typed, the user signs in, and no value leaks."""
    caplog.set_level(logging.DEBUG)
    page = FakePage(LOGIN_SCREEN, FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, handler = tier_with(page, human_acts=True, credentials=_credentials())

    event = await tier.attempt(ctx, "j1")

    assert event.outcome is Outcome.PLANNED
    assert page.typed == {'[name="email"]': USERNAME, '[name="password"]': PASSWORD}
    (challenge,) = handler.seen
    assert (challenge.kind, challenge.prefilled) == ("login", True)
    records = ctx.audit.records()
    flags = [r.payload["meta"] for r in records if r.event_type == "flag"]
    assert {"flag": "sign_in", "status": "prefilled", "host": HOST} in flags
    plan = load_plan(ctx.engine, str(event.application_id))
    leaked = "\n".join(
        [caplog.text, event.model_dump_json(), plan.model_dump_json(), repr(challenge)]
        + [repr(r) for r in records]
    )
    assert PASSWORD not in leaked
    assert USERNAME not in leaked
    assert_closed(opener)


async def test_the_credential_never_reaches_the_database_or_the_whiteboard(tmp_path: Path) -> None:
    """AC-11 (runtime): after a signed-in run no stored row anywhere holds the secret."""
    page = FakePage(LOGIN_SCREEN, FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, _handler = tier_with(page, human_acts=True, credentials=_credentials())

    report = await Supervisor(ctx, tiers=[tier]).run(RunRequest(job_ids=["j1"]))

    assert report.tasks[0].status == "awaiting_approval"
    ctx.engine.dispose()
    stored = b"".join(p.read_bytes() for p in (tmp_path / "data").rglob("*") if p.is_file())
    assert PASSWORD.encode() not in stored
    assert USERNAME.encode() not in stored


async def test_a_login_wall_with_no_stored_sign_in_is_handed_over_untouched(tmp_path: Path) -> None:
    """FR-14: no credentials means the tier types nothing; an unresolved wall is a challenge."""
    page = FakePage(LOGIN_SCREEN, FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, handler = tier_with(page, human_acts=False)

    event = await tier.attempt(ctx, "j1")

    assert event.failure is Failure.CHALLENGE
    assert page.typed == {}
    assert [(c.kind, c.prefilled) for c in handler.seen] == [("login", False)]
    assert application_ids(ctx) == []
    assert_closed(opener)


OTP_SCREEN = Screen(
    fields=[field_row(0, "otp", "Verification code", required=True)], title="Verify it is you"
)


async def test_a_second_factor_after_sign_in_is_left_to_the_user_and_never_planned(
    tmp_path: Path,
) -> None:
    """FR-14: a code page after sign-in is still the user's; unfinished, it is a challenge."""
    page = FakePage(LOGIN_SCREEN, OTP_SCREEN)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, handler = tier_with(page, human_acts=True, credentials=_credentials())

    event = await tier.attempt(ctx, "j1")

    assert (event.outcome, event.failure) == (Outcome.FAILED, Failure.CHALLENGE)
    assert set(page.typed) == {'[name="email"]', '[name="password"]'}
    assert len(handler.seen) == 1
    assert application_ids(ctx) == []
    assert_closed(opener)


async def test_a_second_factor_page_is_never_typed_into_even_with_a_stored_sign_in(
    tmp_path: Path,
) -> None:
    """FR-14: an unexpected sign-in page gets no credential; the user finishes it and we go on."""
    page = FakePage(OTP_SCREEN, FORM)
    opener = FakeOpener(page)
    ctx = context(tmp_path, opener)
    tier, handler = tier_with(page, human_acts=True, credentials=_credentials())

    event = await tier.attempt(ctx, "j1")

    assert event.outcome is Outcome.PLANNED
    assert page.typed == {}
    assert [(c.kind, c.prefilled) for c in handler.seen] == [("login", False)]
    flags = [r.payload["meta"] for r in ctx.audit.records() if r.event_type == "flag"]
    assert {"flag": "sign_in", "status": "unexpected_page", "host": HOST} in flags
    assert_closed(opener)


async def test_an_email_box_hinted_as_username_is_an_ordinary_form_not_a_login_wall(
    tmp_path: Path,
) -> None:
    fields = [dict(f, autocomplete="username") if f["name"] == "email" else f for f in FORM_FIELDS]
    page = FakePage(Screen(fields=fields))
    opener = FakeOpener(page)
    tier, handler = tier_with(page)

    event = await tier.attempt(context(tmp_path, opener), "j1")

    assert event.outcome is Outcome.PLANNED
    assert handler.seen == []


# ---- hard limits, checked statically ---------------------------------------------------------

SOURCES = [
    ROOT / "src" / "odyssean" / "orchestrator" / "tier_browser.py",
    ROOT / "src" / "odyssean" / "orchestrator" / "challenge.py",
    ROOT / "src" / "odyssean" / "apply" / "credentials.py",
]
FORBIDDEN_WORDS = (
    "stealth", "solver", "2captcha", "anticaptcha", "capsolver", "webdriver", "user_agent",
    "useragent", "fingerprint", "proxy", "add_init_script", "reload",
)  # fmt: skip
FORBIDDEN_CALLS = {
    "click",
    "dblclick",
    "tap",
    "press",
    "type",
    "submit",
    "reload",
    "dispatch_event",
}


def _code_only(source: str) -> str:
    """The source with comments and docstrings removed (the docstrings state the limits)."""
    docstrings = {
        node.body[0].lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
        and isinstance(node.body[0].value.value, str)
    }
    kept = [
        token.string
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type != tokenize.COMMENT
        and not (token.type == tokenize.STRING and token.start[0] in docstrings)
    ]
    return " ".join(kept).casefold()


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_the_source_has_no_solving_stealth_or_retry_construct(path: Path) -> None:
    """Section 3, NFR-5: none of the banned words or page verbs exist in the tier's code."""
    source = path.read_text(encoding="utf-8")
    code = _code_only(source)
    assert [word for word in FORBIDDEN_WORDS if word in code] == []
    calls = {
        node.func.attr
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert calls & FORBIDDEN_CALLS == set()


def test_the_check_itself_catches_an_injected_override() -> None:
    injected = "JS = \"Object.defineProperty(navigator, 'webdriver', {get: () => false})\"\n"
    assert "webdriver" in _code_only(injected)
    assert "stealth" not in _code_only('"""No stealth here."""\nX = 1  # nor a solver\n')


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_the_project_denylist_scan_passes_on_the_new_modules(path: Path) -> None:
    """NFR-5: the existing A05 scan (stealth, solver, UA, proxy, init script) stays clean."""
    script = ROOT / "scripts" / "check_no_stealth_denylist.py"
    spec = importlib.util.spec_from_file_location("check_no_stealth_denylist", script)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    label = path.relative_to(ROOT).as_posix()
    assert module.source_problems(label, path.read_text(encoding="utf-8"), in_apply=True) == []


def test_every_module_docstring_states_the_hard_limits() -> None:
    for path in SOURCES:
        doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
        assert "HARD LIMITS" in doc, path.name
        assert "CAPTCHA" in doc, path.name


def test_the_tier_has_no_launch_path_of_its_own() -> None:
    """The browser comes from the environment's opener; Playwright is never imported here."""
    tree = ast.parse(inspect_source(tier_browser))
    imported = {
        (node.module or "") if isinstance(node, ast.ImportFrom) else alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    assert not any(name.startswith("playwright") for name in imported)
    assert "odyssean.apply.browser" not in imported


def inspect_source(module: Any) -> str:
    return Path(module.__file__).read_text(encoding="utf-8")
