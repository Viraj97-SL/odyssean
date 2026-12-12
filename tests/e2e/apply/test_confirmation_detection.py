"""FR-23, AC-23, T-48 (A37): confirmation needs ATS-specific evidence after the user's submit.

Headless Chromium against the localhost mock ATS only. The harness plays the human and clicks
Submit; the observer decides the status from what the page shows.
"""

import hashlib
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from apply_harness import (  # noqa: F401 - fixtures `page` and `server`
    ats_page,
    ats_server,
    human_click_submit,
    human_fill_required,
    page_text,
)

from mock_ats import MockAtsServer
from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.confirm import ConfirmationObserver, attest_submission
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
FORMS = [("greenhouse", "gh01"), ("lever", "lv01"), ("ashby", "ab01")]


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[tuple[HandWrittenFlow, ConfirmationObserver, AuditLog]]:
    engine = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
    audit = AuditLog(engine, clock=lambda: NOW)
    flow = HandWrittenFlow(engine, audit, clock=lambda: NOW)
    observer = ConfirmationObserver(flow, audit, Allowlist([], localhost_harness=True))
    yield flow, observer, audit
    engine.dispose()


def _filled_application(flow: HandWrittenFlow, ats: str) -> str:
    app = f"app-{ats}"
    flow.start(NewApplication(app, "job-1", "Northwind", "direct", ats))
    flow.request_approval(app)
    flow.approve(app, "a" * 64)
    flow.open_browser(app)
    flow.begin_fill(app)
    flow.finish_fill(app)
    return app


@pytest.mark.parametrize(("group", "form"), FORMS)
def test_click_alone_not_confirmed_and_validation_page_unconfirmed(
    stack: Any, page: Any, server: MockAtsServer, tmp_path: Path, group: str, form: str
) -> None:
    """AC-23: a validation page is `submit_unconfirmed`; a confirmation page is `confirmed`."""
    flow, observer, audit = stack
    adapter = default_registry().get(group)
    assert adapter is not None
    app = _filled_application(flow, group)
    page.goto(server.url_for(group, form))

    # Looking at the unsubmitted form, even with the user about to click, proves nothing.
    assert (
        observer.observe(app, adapter, page.url, page_text(page), submit_observed=False)
        is State.FILLED_AWAITING_USER
    )

    human_click_submit(
        page, validate=False
    )  # required fields empty: the mock answers with a validation page
    assert server.posts()
    state = observer.observe(app, adapter, page.url, page_text(page), submit_observed=True)
    assert state is State.SUBMIT_UNCONFIRMED

    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4 synthetic")
    page.goto(server.url_for(group, form))
    human_fill_required(page, server, group, form, cv)
    human_click_submit(page)
    text = page_text(page)
    assert observer.observe(app, adapter, page.url, text, submit_observed=True) is State.CONFIRMED

    evidence = [r for r in audit.records(app) if r.event_type == "confirmation_evidence"]
    assert len(evidence) == 1
    meta = evidence[0].payload["meta"]
    assert meta["rule_id"] == f"{group}:confirmation_page"
    assert meta["url"].endswith(f"/{group}/{form}/confirmation")
    assert "token" not in meta["url"]
    assert len(meta["text_hash"]) == len(hashlib.sha256().hexdigest())
    assert audit.verify().ok


def test_closed_browser_stays_unconfirmed_and_attestation_is_distinct(
    stack: Any, page: Any, server: MockAtsServer
) -> None:
    """AC-23: no confirmation seen leaves `submit_unconfirmed`; only the user command attests."""
    flow, observer, _audit = stack
    adapter = default_registry().get("lever")
    assert adapter is not None
    app = _filled_application(flow, "lever")
    page.goto(server.url_for("lever", "lv01"))
    human_click_submit(page, validate=False)
    observer.observe(app, adapter, page.url, page_text(page), submit_observed=True)
    # The browser is closed: nothing more is observed, and nothing can confirm.
    assert flow.state_of(app) is State.SUBMIT_UNCONFIRMED
    assert attest_submission(flow, app) is State.USER_ATTESTED
    assert flow.state_of(app) is not State.CONFIRMED
