"""FR-30, FR-10, AC-30, C77: privacy and consent page, ranked matches with filters, dismiss/save."""

import html
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from match_seed import seed_jobs
from odyssean.cli import app as cli_app
from odyssean.config.settings import Settings, UISettings
from odyssean.privacy.consent import consent_text
from odyssean.services import privacy as privacy_service
from odyssean.services.cv import add_cv_file, show_profile
from odyssean.ui.app import create_app
from ui_helpers import csrf_token

BASE = "http://127.0.0.1:8765"
GEMINI_FLAG = "ODYSSEAN_PRIVACY_CLOUD_GEMINI_ALLOW_REDACTED_CV_TEXT"
Pair = tuple[TestClient, Settings]


@pytest.fixture
def consent_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[TestClient]:
    """A client whose configuration allows Gemini (so consent can be recorded)."""
    monkeypatch.setenv(GEMINI_FLAG, "true")
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    with TestClient(create_app(UISettings(), app_settings=settings), base_url=BASE) as c:
        yield c


def _post(client: TestClient, path: str, token_page: str, **data: str) -> object:
    return client.post(
        path, data={"csrf_token": csrf_token(client, token_page), **data}, follow_redirects=False
    )


# --- privacy and consent ---------------------------------------------------------------------


def test_privacy_page_lists_providers_and_config_state(client: TestClient) -> None:
    page = client.get("/privacy")
    assert page.status_code == 200
    assert "Providers" in page.text
    assert "gemini" in page.text
    assert "Config allows: no" in page.text
    assert "No name model is installed" in page.text


def test_consent_text_is_identical_to_the_cli_prompt(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """FR-10: the page shows the CLI's consent wording verbatim."""
    page = client.get("/privacy/consent/gemini").text
    shown = re.search(r'<pre class="consent-text" id="consent-text">(.*?)</pre>', page, re.S)
    assert shown is not None
    expected = privacy_service.consent_prompt_text(consent_text("gemini"))
    assert html.unescape(shown.group(1)) == expected
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    monkeypatch.setenv(GEMINI_FLAG, "true")
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "cli-data"))
    monkeypatch.chdir(tmp_path)
    cli = CliRunner().invoke(cli_app, ["privacy", "consent", "gemini"], input="n\n")
    assert expected in cli.output  # the CLI prints that same text before asking
    assert privacy_service.consent_question(consent_text("gemini")) in page


def test_consent_page_warns_when_config_does_not_allow(client: TestClient) -> None:
    page = client.get("/privacy/consent/gemini").text
    assert "does not allow" in page


def test_consent_refused_without_the_box_or_the_flag(client: TestClient) -> None:
    """FR-10: no tick, or config flag off, records nothing and answers 403."""
    unticked = _post(client, "/privacy/consent/gemini", "/privacy/consent/gemini")
    assert unticked.status_code == 403  # type: ignore[attr-defined]
    flag_off = _post(client, "/privacy/consent/gemini", "/privacy/consent/gemini", confirm="yes")
    assert flag_off.status_code == 403  # type: ignore[attr-defined]


def test_consent_grant_and_revoke(consent_client: TestClient) -> None:
    """FR-10: with the flag on, a ticked box records consent; revoke removes it."""
    token_page = "/privacy/consent/gemini"
    declined = _post(consent_client, token_page, token_page)
    assert declined.status_code == 403  # type: ignore[attr-defined]
    granted = _post(consent_client, token_page, token_page, confirm="yes")
    assert granted.status_code == 303  # type: ignore[attr-defined]
    assert "Consent given" in consent_client.get("/privacy").text
    again = _post(consent_client, token_page, token_page, confirm="yes")
    assert again.headers["location"].endswith("consent_exists")  # type: ignore[attr-defined]
    revoked = _post(consent_client, "/privacy/revoke/gemini", "/privacy")
    assert revoked.status_code == 303  # type: ignore[attr-defined]
    assert "No consent given" in consent_client.get("/privacy").text


@pytest.mark.parametrize("provider", ["ollama", "nope"])
def test_consent_for_local_or_unknown_provider_is_a_400(client: TestClient, provider: str) -> None:
    assert client.get(f"/privacy/consent/{provider}").status_code == 400


# --- matches ---------------------------------------------------------------------------------


def test_matches_without_cv_is_404_with_hint(client: TestClient) -> None:
    page = client.get("/matches")
    assert page.status_code == 404
    assert "odyssean cv add" in page.text


def test_matches_before_a_run_and_run_from_the_page(ui_settings: Settings, cv_pdf: Path) -> None:
    """AC-30: matching can be started from the page and then lists ranked jobs."""
    add_cv_file(ui_settings, cv_pdf)
    _, profile = show_profile(ui_settings)
    seed_jobs(ui_settings, [s.skill for s in profile.skills[:3]], seen_at=datetime.now(UTC))
    client = TestClient(create_app(UISettings(), app_settings=ui_settings), base_url=BASE)
    assert "No match run yet" in client.get("/matches").text
    ran = _post(client, "/matches/run", "/matches")
    assert ran.status_code == 303  # type: ignore[attr-defined]
    page = client.get("/matches").text
    assert page.index("Engineer j-match") < page.index("Engineer j-other")


def test_run_without_jobs_table_is_a_clear_error(client: TestClient, cv_pdf: Path) -> None:
    from ui_helpers import upload

    upload(client, cv_pdf)
    response = _post(client, "/matches/run", "/cv")
    assert response.status_code == 400  # type: ignore[attr-defined]
    assert "db init" in response.text  # type: ignore[attr-defined]


def test_ranked_list_filters_by_text(matched_client: Pair) -> None:
    client, _ = matched_client
    page = client.get("/matches").text
    assert "Engineer j-match" in page
    assert "Engineer j-other" in page
    narrowed = client.get("/matches?q=j-match").text
    assert "Engineer j-match" in narrowed
    assert "Engineer j-other" not in narrowed
    assert "No matches to show" in client.get("/matches?q=zzz").text


def test_dismiss_removes_from_default_list_and_shows_when_asked(matched_client: Pair) -> None:
    """AC-30: dismiss removes the job from the default list; it is listed under Dismissed."""
    client, _ = matched_client
    done = _post(client, "/matches/mark", "/matches", job_id="j-match", mark="dismissed")
    assert done.status_code == 303  # type: ignore[attr-defined]
    assert "Engineer j-match" not in client.get("/matches").text
    assert "Engineer j-match" in client.get("/matches?view=dismissed").text
    assert "Engineer j-match" not in client.get("/matches?view=saved").text


def test_save_and_clear_mark(matched_client: Pair) -> None:
    client, _ = matched_client
    _post(client, "/matches/mark", "/matches", job_id="j-match", mark="saved")
    saved = client.get("/matches?view=saved").text
    assert "Engineer j-match" in saved
    assert "Engineer j-other" not in saved
    _post(client, "/matches/mark", "/matches", job_id="j-match", mark="clear")
    assert "Engineer j-match" not in client.get("/matches?view=saved").text


def test_mark_unknown_job_is_404_and_needs_csrf(matched_client: Pair) -> None:
    client, _ = matched_client
    assert (
        _post(client, "/matches/mark", "/matches", job_id="nope", mark="saved").status_code == 404
    )  # type: ignore[attr-defined]
    bare = client.post("/matches/mark", data={"job_id": "j-match", "mark": "saved"})
    assert bare.status_code == 403
    assert client.post("/matches/run").status_code == 403


def test_mark_redirect_stays_on_this_site(matched_client: Pair) -> None:
    """T-36: the `back` field cannot send the browser to another origin."""
    client, _ = matched_client
    sent = _post(
        client, "/matches/mark", "/matches", job_id="j-match", mark="saved", back="//evil.example/x"
    )
    assert sent.headers["location"].startswith("/matches")  # type: ignore[attr-defined]


def test_stale_corpus_notice(ui_settings: Settings, cv_pdf: Path) -> None:
    """FR-23: postings last seen long ago produce a notice on the list."""
    add_cv_file(ui_settings, cv_pdf)
    seed_jobs(ui_settings, [], seen_at=datetime.now(UTC) - timedelta(days=60))
    client = TestClient(create_app(UISettings(), app_settings=ui_settings), base_url=BASE)
    assert "may be out of date" in client.get("/matches").text


def test_fresh_corpus_has_no_notice(matched_client: Pair) -> None:
    client, _ = matched_client
    assert "out of date" not in client.get("/matches").text


def test_redirect_with_a_query_appends_the_notice_with_an_ampersand() -> None:
    """FR-30: `/matches?view=saved` plus a notice stays a valid query (C80)."""
    from odyssean.ui.routes.common import redirect

    assert (
        redirect("/matches?view=saved", "x").headers["location"] == "/matches?view=saved&notice=x"
    )
    assert redirect("/cv", "x").headers["location"] == "/cv?notice=x"
