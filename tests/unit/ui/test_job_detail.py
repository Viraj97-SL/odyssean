"""FR-30, FR-23, AC-30, C78: job detail with explanation, gaps, evidence in context, banners."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from match_seed import seed_jobs
from odyssean.config.settings import Settings, UISettings
from odyssean.profile.models import SourceSpan
from odyssean.services.cv import add_cv_file, show_profile
from odyssean.services.match import run_matching
from odyssean.ui.app import create_app
from odyssean.ui.context import snippet_around
from ui_helpers import csrf_token

BASE = "http://127.0.0.1:8765"
Pair = tuple[TestClient, Settings]


def test_evidence_span_in_context_and_degraded_banner(matched_client: Pair) -> None:
    """AC-30: the gap's quote is shown inside the surrounding posting text, marked; a run
    without the optional ranking stages says so (FR-22)."""
    client, _ = matched_client
    page = client.get("/jobs/j-match")
    assert page.status_code == 200
    text = page.text
    assert "Engineer j-match at Acme" in text
    assert "Gaps" in text
    assert "<mark>Kubernetes</mark>" in text  # the span, marked inside its sentence
    assert "and <mark>Kubernetes</mark> experience" in text  # with the text around it
    assert "Degraded run" in text
    assert "Matched skills" in text
    assert "Fit with your filters" in text


def test_detail_has_dismiss_and_save_forms_with_csrf(matched_client: Pair) -> None:
    client, _ = matched_client
    text = client.get("/jobs/j-match").text
    assert 'action="/matches/mark"' in text
    assert text.count('name="csrf_token"') >= 2
    token = csrf_token(client, "/jobs/j-match")
    done = client.post(
        "/matches/mark",
        data={"csrf_token": token, "job_id": "j-match", "mark": "saved", "back": "/jobs/j-match"},
        follow_redirects=False,
    )
    assert done.headers["location"].startswith("/jobs/j-match")
    assert "saved" in client.get("/jobs/j-match").text


def test_unknown_job_is_404(matched_client: Pair) -> None:
    client, _ = matched_client
    assert client.get("/jobs/nope").status_code == 404


def test_stale_corpus_notice_on_detail(ui_settings: Settings, cv_pdf: Path) -> None:
    """FR-23: a detail page for old postings carries the stale notice; fresh ones do not."""
    add_cv_file(ui_settings, cv_pdf)
    _, profile = show_profile(ui_settings)
    old = datetime.now(UTC) - timedelta(days=60)
    seed_jobs(ui_settings, [s.skill for s in profile.skills[:3]], seen_at=old)
    run_matching(ui_settings)
    client = TestClient(create_app(UISettings(), app_settings=ui_settings), base_url=BASE)
    assert "may be out of date" in client.get("/jobs/j-match").text


def test_fresh_detail_has_no_stale_notice(matched_client: Pair) -> None:
    client, _ = matched_client
    assert "may be out of date" not in client.get("/jobs/j-match").text


def test_no_cv_text_or_identity_on_the_page(matched_client: Pair) -> None:
    """FR-27, T-37: the page carries no name, email or phone from the CV."""
    client, settings = matched_client
    _, profile = show_profile(settings)
    text = client.get("/jobs/j-match").text
    for value in (profile.identity.name, profile.identity.email, profile.identity.phone):
        if value:
            assert value not in text


@pytest.mark.parametrize(
    ("text", "span", "expected"),
    [
        (
            "We need <b>Go</b> now",
            SourceSpan(start=8, end=14, quote="<b>Go<"),
            ("We need ", "<b>Go<", "/b> now"),
        ),
        ("abc", SourceSpan(start=0, end=2, quote="zz"), ("", "zz", "")),  # offsets do not match
        ("x" * 200 + "SQL" + "y" * 200, SourceSpan(start=200, end=203, quote="SQL"), None),
    ],
)
def test_snippet_around(text: str, span: SourceSpan, expected: tuple[str, str, str] | None) -> None:
    got = snippet_around(text, span, radius=20)
    if expected is None:
        assert got.quote == "SQL"
        assert got.before.startswith("…")
        assert got.after.endswith("…")
        assert len(got.before) <= 21
    else:
        assert (got.before, got.quote, got.after) == expected
