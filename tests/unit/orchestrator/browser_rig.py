"""A fake visible browser and a seeded job for the tier 3 tests (SPEC-006 FR-8).

The opener hands back a fake page whose "screens" a test scripts; `advance` plays the human acting
in the window. Stores are throwaway SQLite files and the CV is a synthetic profile.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, insert, select, update

from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.launch import LaunchSpec
from odyssean.apply.open import BrowserSession
from odyssean.apply.preconditions import PostingPage
from odyssean.apply.schema.dom_snapshot import SNAPSHOT_SCRIPT
from odyssean.apply.settings import ApplySettings
from odyssean.apply.store.migrate import open_apply_store
from odyssean.apply.store.tables import applications
from odyssean.config.settings import Settings
from odyssean.cv.profile_store import save_parsed_profile
from odyssean.orchestrator.challenge import Challenge
from odyssean.orchestrator.tier_browser import BrowserTier
from odyssean.profile.models import CandidateProfile, Identity
from odyssean.services import apply as service
from odyssean.services.apply_env import ApplyEnvironment, greenhouse_schema_loader
from odyssean.storage.cv_tables import cv_file
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table
from snapshot_helpers import seed_jobs

ROOT = Path(__file__).resolve().parents[3]
HOST = "jobs.lever.co"
LEVER_URL = f"https://{HOST}/acme/0c1b2a3d-0000-4000-8000-000000000001/apply"
USERNAME = "synthetic.user@example.org"
PASSWORD = "S3cret-canary-value-91x"  # synthetic
CAPTCHA = ".h-captcha"
CV_ID = "cv_0123456789abcdef"
FILE_HASH = "a" * 64


# ---- the fake browser ------------------------------------------------------------------------


def field_row(index: int, name: str, label: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "index": index, "tag": "input", "type": "text", "name": name, "id": "", "label": label,
        "group_label": "", "section": "", "aria_label": "", "help": "", "placeholder": "",
        "value": "", "required": False, "disabled": False, "read_only": False, "multiple": False,
        "autocomplete": "", "accept": "", "max_length": None, "form_action": "/apply",
        "reasons": [], "options": [],
    }  # fmt: skip
    return base | over


FORM_FIELDS = [
    field_row(0, "name", "Full name", required=True),
    field_row(1, "email", "Email", type="email", required=True),
    field_row(2, "phone", "Phone", type="tel"),
    field_row(3, "resume", "Resume/CV", type="file"),
    field_row(4, "comments", "Additional information", tag="textarea", type="textarea"),
    field_row(5, "website_hp", "Leave empty", reasons=["display_none"]),
]
LOGIN_FIELDS = [
    field_row(0, "email", "Email", type="email", form_action="/session"),
    field_row(1, "password", "Password", type="password", form_action="/session"),
]


@dataclass
class Screen:
    """What the page shows at one moment."""

    fields: list[dict[str, Any]] = field(default_factory=lambda: list(FORM_FIELDS))
    title: str = "Apply: Engineer"
    text: str = "Submit your application"
    selectors: frozenset[str] = frozenset()
    status: int = 200
    url: str | None = None


FORM = Screen()
CAPTCHA_SCREEN = Screen(fields=[], title="Just checking", selectors=frozenset({CAPTCHA}))
LOGIN_SCREEN = Screen(fields=LOGIN_FIELDS, title="Sign in")


class FakeLocator:
    def __init__(self, page: "FakePage", selector: str) -> None:
        self._page, self._selector = page, selector

    def count(self) -> int:
        return 1

    def fill(self, value: str) -> None:
        self._page.record("fill")
        self._page.typed[self._selector] = value


class FakeContext:
    def __init__(self, page: "FakePage") -> None:
        self.pages = [page]
        self.routes: list[str] = []
        self.listeners: list[str] = []

    def route(self, pattern: str, handler: Any) -> None:
        self.routes.append(pattern)

    def unroute(self, pattern: str, handler: Any) -> None:
        self.routes.remove(pattern)

    def on(self, event: str, handler: Any) -> None:
        self.listeners.append(event)

    def remove_listener(self, event: str, handler: Any) -> None:
        self.listeners.remove(event)


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status


class FakePage:
    """A page with scripted screens; `advance` is the human acting in the browser window."""

    def __init__(self, *screens: Screen, goto_error: Exception | None = None) -> None:
        self._screens = list(screens)
        self._at = 0
        self._goto_error = goto_error
        self._url = "about:blank"
        self.calls: list[str] = []
        self.threads: set[int] = set()
        self.typed: dict[str, str] = {}
        self.context = FakeContext(self)

    def record(self, name: str) -> None:
        self.calls.append(name)
        self.threads.add(threading.get_ident())

    def advance(self) -> None:
        self._at = min(self._at + 1, len(self._screens) - 1)

    @property
    def _screen(self) -> Screen:
        return self._screens[self._at]

    @property
    def url(self) -> str:
        return self._screen.url or self._url

    def goto(self, url: str) -> _Response:
        self.record("goto")
        if self._goto_error is not None:
            raise self._goto_error
        self._url = url
        return _Response(self._screen.status)

    def title(self) -> str:
        self.record("title")
        return self._screen.title

    def inner_text(self, selector: str) -> str:
        self.record("inner_text")
        return self._screen.text

    def query_selector(self, selector: str) -> object | None:
        self.record("query_selector")
        return object() if selector in self._screen.selectors else None

    def evaluate(self, expression: str) -> dict[str, Any]:
        self.record("evaluate")
        assert expression == SNAPSHOT_SCRIPT  # the one fixed, reviewed script and nothing else
        return {"fields": self._screen.fields, "controls": [], "truncated": False}

    def locator(self, selector: str) -> FakeLocator:
        self.record("locator")
        return FakeLocator(self, selector)

    def on(self, event: str, handler: Any) -> None:
        self.record("on")

    def opener(self) -> None:
        return None


class FakeOpener:
    def __init__(self, page: FakePage, *, error: Exception | None = None) -> None:
        self.page = page
        self.error = error
        self.specs: list[LaunchSpec] = []
        self.closes = 0
        self.threads: set[int] = set()
        self.open_now = 0

    def __call__(self, spec: LaunchSpec) -> BrowserSession:
        self.threads.add(threading.get_ident())
        self.specs.append(spec)
        if self.error is not None:
            raise self.error
        self.open_now += 1
        return BrowserSession(self.page, self._close, self.page.context)

    def _close(self) -> None:
        self.threads.add(threading.get_ident())
        self.closes += 1
        self.open_now -= 1


class RecordingHandler:
    """A `ChallengeHandler` double: the human acts (or not) and the probe is consulted once."""

    def __init__(self, page: FakePage, *, human_acts: bool) -> None:
        self._page, self._human_acts = page, human_acts
        self.seen: list[Challenge] = []
        self.threads: set[int] = set()

    def handle(self, challenge: Challenge) -> bool:
        self.seen.append(challenge)
        self.threads.add(threading.get_ident())
        if self._human_acts:
            self._page.advance()
        return not challenge.still_present()


# ---- a job, a CV and an environment ----------------------------------------------------------


async def _posting(url: str) -> PostingPage:
    return PostingPage("Engineer", "We are hiring an engineer.")


def context(
    tmp_path: Path,
    opener: Callable[[LaunchSpec], BrowserSession],
    *,
    apply_url: str = LEVER_URL,
    with_cv: bool = True,
) -> service.ApplyContext:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    jobs = create_db_engine(settings)
    seed_jobs(jobs, [{"job_id": "j1", "company_name": "Acme Ltd"}])
    with jobs.begin() as conn:
        conn.execute(
            update(job_table).where(job_table.c.job_id == "j1").values(apply_url=apply_url)
        )
    jobs.dispose()
    engine = open_apply_store(settings)
    if with_cv:
        _store_synthetic_cv(engine)
    env = ApplyEnvironment(
        registry=default_registry(),
        allowlist=Allowlist([HOST]),
        opener=opener,
        schema_loader=greenhouse_schema_loader,
        fetch_posting=_posting,
        wait_for_user=lambda session, tick: None,
    )
    return service.ApplyContext(settings, ApplySettings(), engine, lambda s, a: env)


def _store_synthetic_cv(engine: Engine) -> None:
    """A parsed profile for an invented person, written straight to the store (no PDF parse)."""
    with engine.begin() as conn:
        conn.execute(
            insert(cv_file).values(
                cv_id=CV_ID,
                content_hash=FILE_HASH,
                extension=".pdf",
                size_bytes=1,
                page_count=1,
                stored_path="synthetic.pdf",
                created_at=datetime.now(UTC),
            )
        )
    save_parsed_profile(
        engine,
        CV_ID,
        CandidateProfile(
            profile_id=CV_ID,
            parse_method="pdfplumber",
            source_file_hash=FILE_HASH,
            identity=Identity(
                name="Alex Example", email="alex.example@example.org", phone="07700 900123"
            ),
        ),
    )


def application_ids(ctx: service.ApplyContext) -> list[str]:
    with ctx.engine.connect() as conn:
        return list(conn.execute(select(applications.c.application_id)).scalars())


def tier_with(page: FakePage, *, human_acts: bool = False, **kw: Any) -> tuple[BrowserTier, Any]:
    handler = RecordingHandler(page, human_acts=human_acts)
    return BrowserTier(handler, **kw), handler


def assert_closed(opener: FakeOpener) -> None:
    assert opener.closes == len(opener.specs) == 1
    assert opener.open_now == 0
    assert opener.page.context.routes == []  # the navigation guard was removed again
    assert opener.page.context.listeners == []
