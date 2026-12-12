"""A03/A04 (FR-1, FR-33; AC-1; T-44): exact host matching, hard blocks, navigation guard."""

from dataclasses import dataclass
from typing import Literal

import pytest

from odyssean.apply.allowlist import Allowlist, classify_apply_url, host_of
from odyssean.apply.hosts import FLOOR_HOSTS
from odyssean.apply.navigation import NavigationGuard

ALLOW = Allowlist(FLOOR_HOSTS)

LOOKALIKES = [
    "https://jobs.lever.co.evil.example/acme/123",
    "https://evil-jobs.lever.co/acme/123",
    "https://jobs.lever.co.evil.example./x",
    "https://xjobs.lever.co/x",
    "https://jobs-lever.co/x",
    "https://jobs.lever.com/x",
    "https://lever.co/x",
    "https://sub.jobs.lever.co/x",  # subdomains of an allowlisted host are not allowlisted
    "https://evil.example/jobs.lever.co",
    "https://evil.example/?u=https://jobs.lever.co/x",
    "https://evil.example#@jobs.lever.co",
    "https://jobs.lever.co@evil.example/x",  # userinfo trick: real host is evil.example
    "https://evil.example\\@jobs.lever.co/x",  # backslash: browsers read the host as evil.example
    "https://evil.example%2f@jobs.lever.co/x",
    "https://jobs.lever.co%2eevil.example/x",
    "https://jobs.lever.co:8443/x",  # same name, other port
    "https://jobs.leve\u0433.co/x",  # Cyrillic lookalike character
    "https://xn--jobs-lever-9ib.co/x",
    "http://jobs.lever.co/x",  # downgrade
    "ftp://jobs.lever.co/x",
    "javascript:alert(1)//jobs.lever.co",
    "data:text/html,jobs.lever.co",
    "file:///jobs.lever.co",
    "blob:https://jobs.lever.co/uuid",
    "about:blank",
    "//jobs.lever.co/x",
    "jobs.lever.co/x",
    "",
    " https://jobs.lever.co/x",
    "https://jobs.lever.co/x\n",
    "https://jobs.lever.co\t.evil.example/x",
    "https://127.0.0.1/x",
    "https://[::1]/x",
    "https://2130706433/x",
]

GOOD = [
    "https://jobs.lever.co/acme/123",
    "https://JOBS.LEVER.CO/acme/123",
    "https://jobs.lever.co./acme/123",
    "https://jobs.lever.co:443/acme/123",
    "https://boards.greenhouse.io/acme/jobs/1",
    "https://job-boards.greenhouse.io/acme/jobs/1",
    "https://jobs.ashbyhq.com/acme/uuid/application",
]

BLOCKED = [
    "https://www.linkedin.com/jobs/view/1",
    "https://linkedin.com/jobs/1",
    "https://uk.indeed.com/viewjob?jk=1",
    "https://indeed.com/x",
    "https://LinkedIn.com./x",
]


@pytest.mark.parametrize("url", GOOD)
def test_exact_host_accepted(url: str) -> None:
    assert ALLOW.permits(url)
    assert classify_apply_url(url, ALLOW).automatable


@pytest.mark.parametrize("url", LOOKALIKES)
def test_exact_host_and_lookalike_and_hard_block_lookalikes(url: str) -> None:
    """FR-1: only the exact allowlisted hosts pass; every lookalike is refused."""
    assert not ALLOW.permits(url)
    result = classify_apply_url(url, ALLOW)
    assert not result.automatable
    assert result.label == "apply manually"


@pytest.mark.parametrize("url", BLOCKED)
def test_exact_host_and_lookalike_and_hard_block(url: str) -> None:
    """FR-1: LinkedIn and Indeed are hard-blocked; the reason says so."""
    assert not ALLOW.permits(url)
    result = classify_apply_url(url, ALLOW)
    assert not result.automatable
    assert result.hard_blocked


@pytest.mark.parametrize("host", ["linkedin.com", "www.linkedin.com", "uk.indeed.com"])
def test_hard_blocked_host_cannot_enter_allowlist(host: str) -> None:
    """FR-1: not overridable even by constructing an Allowlist directly."""
    with pytest.raises(ValueError, match="hard-blocked"):
        Allowlist([*FLOOR_HOSTS, host])


def test_classification_keeps_link_for_manual_apply() -> None:
    """FR-1: an off-list job is shown as 'apply manually' with its link."""
    result = classify_apply_url("https://careers.example.com/apply/9", ALLOW)
    assert result.label == "apply manually"
    assert result.url == "https://careers.example.com/apply/9"


def test_none_apply_url_is_manual() -> None:
    assert not classify_apply_url(None, ALLOW).automatable


def test_host_of_rejects_ambiguous_urls() -> None:
    assert host_of("https://jobs.lever.co/x") == "jobs.lever.co"
    assert host_of("https://evil.example\\@jobs.lever.co/") is None
    assert host_of("not a url") is None


def test_localhost_harness_is_explicit_opt_in() -> None:
    """FR-3, FR-32: plain-http localhost is accepted only when the harness asks, and only there."""
    assert not ALLOW.permits("http://127.0.0.1:8123/form")
    harness = Allowlist(FLOOR_HOSTS, localhost_harness=True)
    assert harness.permits("http://127.0.0.1:8123/form")
    assert harness.permits("http://localhost:8123/form")
    assert not harness.permits("http://127.0.0.1.evil.example:8123/form")
    assert not harness.permits("http://localhost.evil.example/form")
    assert not harness.permits("https://jobs.lever.co.evil.example/")


# ---- A04: navigation guard ----

Kind = Literal["navigation", "redirect", "frame", "popup", "new_tab"]


@dataclass(frozen=True)
class FakeEvent:
    url: str
    kind: Kind = "navigation"
    target_id: str = "page-1"


def test_exact_host_redirect_iframe_popup() -> None:
    """FR-1, FR-33: every navigation, redirect, frame, popup and new tab is checked."""
    guard = NavigationGuard(ALLOW)
    ok = "https://jobs.lever.co/acme/1"
    bad = "https://jobs.lever.co.evil.example/acme/1"
    assert guard.check(FakeEvent(ok)).allowed
    assert guard.check(FakeEvent(ok, "redirect", "t2")).allowed
    assert guard.check(FakeEvent(ok, "frame", "t3")).allowed
    for index, kind in enumerate(("navigation", "redirect", "frame", "popup", "new_tab")):
        verdict = NavigationGuard(ALLOW).check(FakeEvent(bad, kind, f"x{index}"))  # type: ignore[arg-type]
        assert not verdict.allowed, kind
        assert "jobs.lever.co.evil.example" in verdict.message


def test_redirect_chain_aborts_at_first_off_list_hop() -> None:
    """T-44: an allowlisted page that redirects off-list aborts automation on that target."""
    guard = NavigationGuard(ALLOW)
    assert guard.check(FakeEvent("https://boards.greenhouse.io/a/jobs/1")).allowed
    hop = guard.check(FakeEvent("https://tracker.example/r?u=1", "redirect"))
    assert not hop.allowed
    assert guard.is_aborted("page-1")
    # Even an allowlisted URL is refused on an aborted target; the user takes over.
    assert not guard.check(FakeEvent("https://boards.greenhouse.io/a/jobs/1")).allowed
    # Other targets are unaffected until they violate.
    assert guard.check(FakeEvent("https://jobs.lever.co/a/1", target_id="page-2")).allowed


def test_violations_are_recorded_and_user_is_informed() -> None:
    guard = NavigationGuard(ALLOW)
    guard.check(FakeEvent("https://evil.example/x", "popup", "p9"))
    assert [v.url for v in guard.violations] == ["https://evil.example/x"]
    assert "manually" in guard.violations[0].message or "stopped" in guard.violations[0].message


@pytest.mark.parametrize("url", ["about:blank", "about:srcdoc"])
def test_blank_popup_denied_but_blank_frame_allowed(url: str) -> None:
    """Inert about: frames (embedded widgets) pass; an about:blank popup or tab does not."""
    assert NavigationGuard(ALLOW).check(FakeEvent(url, "frame")).allowed
    assert not NavigationGuard(ALLOW).check(FakeEvent(url, "popup")).allowed
    assert not NavigationGuard(ALLOW).check(FakeEvent(url, "new_tab")).allowed
    assert not NavigationGuard(ALLOW).check(FakeEvent(url, "navigation")).allowed


@pytest.mark.parametrize("url", LOOKALIKES + BLOCKED)
@pytest.mark.parametrize("kind", ["navigation", "redirect", "frame", "popup", "new_tab"])
def test_every_event_kind_refuses_every_bad_url(url: str, kind: Kind) -> None:
    if kind == "frame" and url == "about:blank":
        pytest.skip("covered by the blank-frame test")
    assert not NavigationGuard(ALLOW).check(FakeEvent(url, kind)).allowed
