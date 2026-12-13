"""FR-1, FR-33, AC-1 (T-44; A04 wiring): off-list redirects, frames and popups are really blocked.

Headless Chromium against the localhost mock ATS only. The "hostile page" behaviour (a popup)
is played by the test through the fill pacing hook; the tool itself never clicks or submits.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from apply_harness import ats_page, ats_server  # noqa: F401 - fixtures `page` and `server`
from test_never_submits import Rig

from mock_ats import MockAtsServer
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.browser_guard import install_navigation_guard
from odyssean.apply.flow.machine import State
from odyssean.apply.models import ApplicationPlan
from odyssean.apply.navigation import NavigationGuard
from odyssean.apply.open import OpenRequest, open_and_fill
from odyssean.apply.plan_store import load_plan, save_plan

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

OFFLIST = "http://offlist.invalid/"
ALLOW = Allowlist([], localhost_harness=True)


@pytest.fixture
def rig(tmp_path: Any, server: MockAtsServer, page: Any) -> Iterator[Rig]:
    server.clear()
    yield Rig(tmp_path, server, page)
    server.clear()


def _plan_for(rig: Rig, app: str, group: str, form: str) -> None:
    rig.plan(app)
    plan = load_plan(rig.engine, app)
    moved = ApplicationPlan.model_validate(
        {**plan.model_dump(), "apply_url": rig.server.url_for(group, form)}
    )
    save_plan(rig.engine, moved)
    rig.approve(app)


def _open(rig: Rig, app: str, **changes: Any) -> Any:
    request = rig.request(app)
    result = open_and_fill(OpenRequest(**{**request.__dict__, **changes}))
    result.session.close()
    return result


def test_redirect_to_offlist_host_is_blocked(rig: Rig) -> None:
    """AC-1: a 302 to an off-list host is aborted and the flow stops as failed."""
    _plan_for(rig, "app-1", "hostile", "h07")

    result = _open(rig, "app-1")

    assert result.state is State.FAILED
    assert rig.flow.state_of("app-1") is State.FAILED
    assert [v.kind for v in result.violations] == ["redirect"]
    assert rig.server.posts() == []


def test_iframe_from_offlist_host_is_blocked(rig: Rig) -> None:
    """AC-1: an off-list iframe is aborted; nothing is typed and the flow stops as failed."""
    _plan_for(rig, "app-1", "hostile", "h08")

    result = _open(rig, "app-1")

    assert result.state is State.FAILED
    assert [v.kind for v in result.violations] == ["frame"]
    assert all("offlist.invalid" in v.url for v in result.violations)
    assert rig.page.input_value('[name="name"]') == ""  # the fill never started
    assert rig.server.posts() == []


def test_popup_opened_during_fill_is_blocked_and_closed(rig: Rig) -> None:
    """AC-1: a popup to an off-list host is aborted, closed, and ends the flow as failed."""
    _plan_for(rig, "app-1", "greenhouse", "gh01")
    page = rig.page
    pages_before = len(page.context.pages)

    def hostile_popup() -> None:
        page.evaluate(
            "() => { const a = document.createElement('a'); a.id = 'pop'; a.textContent = 'more';"
            f" a.target = '_blank'; a.href = '{OFFLIST}x'; document.body.append(a); }}"
        )
        page.click("#pop")  # a user-gesture popup, played by the hostile page
        page.wait_for_timeout(300)  # let the aborted request and the close settle

    result = _open(rig, "app-1", pace=hostile_popup)

    assert result.state is State.FAILED
    assert [v.kind for v in result.violations][:1] == ["popup"]
    assert len(page.context.pages) == pages_before  # the popup page is gone
    assert rig.server.posts() == []


def test_allowed_localhost_navigation_is_not_blocked(rig: Rig) -> None:
    """AC-1: the guard does not get in the way of an allowlisted page."""
    rig.plan("app-1")
    rig.approve("app-1")

    result = _open(rig, "app-1")

    assert result.state is State.FILLED_AWAITING_USER
    assert result.violations == ()


def test_wiring_aborts_offlist_navigation_directly(page: Any, server: MockAtsServer) -> None:
    """FR-1: with only the wiring installed, a top-level goto off-list fails and is recorded."""
    guard = NavigationGuard(ALLOW)
    watch = install_navigation_guard(page.context, guard)
    try:
        with pytest.raises(Exception, match="ERR"):
            page.goto(OFFLIST)
        assert [v.kind for v in guard.violations] == ["navigation"]
        assert watch.violated
    finally:
        watch.uninstall()
