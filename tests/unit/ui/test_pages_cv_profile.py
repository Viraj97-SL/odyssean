"""FR-30, FR-6, AC-30, C76: CV upload with the parse report, and profile review and edit."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ui_helpers import csrf_token, upload


def _stored(client: TestClient, pdf: Path) -> None:
    response = upload(client, pdf)
    assert response.status_code == 303


def test_cv_page_without_cv_shows_form_and_labels(client: TestClient) -> None:
    """AC-30: the upload page renders with a labelled file input and the CSRF token."""
    page = client.get("/cv")
    assert page.status_code == 200
    assert '<label for="cv-file">' in page.text
    assert 'name="csrf_token"' in page.text
    assert "No CV is stored yet" in page.text
    assert "<script>" not in page.text.replace("<script src=", "")


def test_upload_shows_parse_report(client: TestClient, cv_pdf: Path) -> None:
    """AC-30: uploading a synthetic CV redirects to a page with the parse report."""
    response = upload(client, cv_pdf)
    assert response.status_code == 303
    page = client.get("/cv?notice=cv_added")
    assert "CV stored and parsed" in page.text
    assert "Parse report" in page.text
    assert "Fields extracted" in page.text


def test_upload_without_csrf_token_is_refused(client: TestClient, cv_pdf: Path) -> None:
    """T-36: a state-changing page route refuses a post without the token."""
    response = client.post(
        "/cv", files={"file": (cv_pdf.name, cv_pdf.read_bytes(), "application/pdf")}
    )
    assert response.status_code == 403


def test_upload_wrong_type_is_a_readable_error(client: TestClient) -> None:
    """FR-1: the shared CV validation refuses a text file; the page says why."""
    token = csrf_token(client)
    response = client.post(
        "/cv",
        data={"csrf_token": token},
        files={"file": ("cv.txt", b"hello", "text/plain")},
    )
    assert response.status_code == 415
    assert 'role="alert"' in response.text


def test_upload_over_limit_is_refused(client: TestClient) -> None:
    """FR-1, T-36: an oversized body is refused before it is read."""
    token = csrf_token(client)
    big = b"%PDF-" + b"0" * (11 * 1024 * 1024)
    response = client.post(
        "/cv", data={"csrf_token": token}, files={"file": ("big.pdf", big, "application/pdf")}
    )
    assert response.status_code == 413


def test_profile_page_lists_parsed_items(client: TestClient, cv_pdf: Path) -> None:
    """FR-6: the profile page shows skills, roles, education and preferences with forms."""
    _stored(client, cv_pdf)
    page = client.get("/profile")
    assert page.status_code == 200
    for heading in ("Skills", "Roles", "Education", "Preferences"):
        assert f">{heading}</h2>" in page.text
    assert 'aria-label="Remove skill' in page.text
    assert page.text.count('name="csrf_token"') >= 4


def test_profile_without_cv_is_404_with_hint(client: TestClient) -> None:
    page = client.get("/profile")
    assert page.status_code == 404
    assert "odyssean cv add" in page.text


def test_add_and_remove_skill(client: TestClient, cv_pdf: Path) -> None:
    """FR-6: a user-added skill appears and can be removed again."""
    _stored(client, cv_pdf)
    token = csrf_token(client, "/profile")
    added = client.post(
        "/profile/skills/add", data={"csrf_token": token, "label": "Kubernetes"},
        follow_redirects=False,
    )  # fmt: skip
    assert added.status_code == 303
    assert "Kubernetes" in client.get("/profile").text
    removed = client.post(
        "/profile/skills/remove", data={"csrf_token": token, "label": "Kubernetes"},
        follow_redirects=False,
    )  # fmt: skip
    assert removed.status_code == 303
    assert "Remove skill Kubernetes" not in client.get("/profile").text


def test_remove_unknown_skill_is_404(client: TestClient, cv_pdf: Path) -> None:
    _stored(client, cv_pdf)
    token = csrf_token(client, "/profile")
    response = client.post(
        "/profile/skills/remove", data={"csrf_token": token, "label": "Nonexistent Thing"}
    )
    assert response.status_code == 404


def test_skill_label_is_escaped(client: TestClient, cv_pdf: Path) -> None:
    """T-36: user text is rendered escaped."""
    _stored(client, cv_pdf)
    token = csrf_token(client, "/profile")
    client.post("/profile/skills/add", data={"csrf_token": token, "label": "<script>x()</script>"})
    page = client.get("/profile").text
    assert "<script>x()" not in page
    assert "&lt;script&gt;" in page


def test_remove_role_and_education(client: TestClient, cv_pdf: Path) -> None:
    _stored(client, cv_pdf)
    token = csrf_token(client, "/profile")
    before = client.get("/profile").text.count('action="/profile/roles/remove"')
    assert before >= 1
    client.post("/profile/roles/remove", data={"csrf_token": token, "index": "0"})
    after = client.get("/profile").text.count('action="/profile/roles/remove"')
    assert after == before - 1
    bad = client.post("/profile/education/remove", data={"csrf_token": token, "index": "99"})
    assert bad.status_code in (404, 400)


def test_set_preferences(client: TestClient, cv_pdf: Path) -> None:
    """FR-5, FR-6: preferences are saved and shown again; a bad number is a clean 400."""
    _stored(client, cv_pdf)
    token = csrf_token(client, "/profile")
    saved = client.post(
        "/profile/prefs",
        data={
            "csrf_token": token, "locations": "London, Leeds", "work_models": ["hybrid"],
            "salary_floor": "60000", "seniority_min": "mid", "needs_sponsorship": "no",
        },
        follow_redirects=False,
    )  # fmt: skip
    assert saved.status_code == 303
    page = client.get("/profile").text
    assert 'value="London, Leeds"' in page
    assert "currently 60000" in page
    assert 'value="hybrid" checked' in page
    bad = client.post("/profile/prefs", data={"csrf_token": token, "salary_floor": "lots"})
    assert bad.status_code == 400


def test_reupload_after_edit_needs_confirmation(client: TestClient, cv_pdf: Path) -> None:
    """FR-6: a re-parse that would drop user edits asks first (409), then replaces on request."""
    _stored(client, cv_pdf)
    token = csrf_token(client, "/profile")
    client.post("/profile/skills/add", data={"csrf_token": token, "label": "Kubernetes"})
    again = upload(client, cv_pdf)
    assert again.status_code == 409
    assert "replace" in again.text.lower()
    confirmed = upload(client, cv_pdf, replace_edits="yes")
    assert confirmed.status_code == 303


def test_delete_cv_requires_confirmation(client: TestClient, cv_pdf: Path) -> None:
    """FR-7: deletion needs the confirm box, then nothing remains."""
    _stored(client, cv_pdf)
    token = csrf_token(client, "/profile")
    assert client.post("/cv/delete", data={"csrf_token": token}).status_code == 404
    done = client.post(
        "/cv/delete", data={"csrf_token": token, "confirm": "yes"}, follow_redirects=False
    )
    assert done.status_code == 303
    assert client.get("/profile").status_code == 404


@pytest.mark.parametrize("path", ["/cv", "/profile"])
def test_pages_have_landmarks_and_no_external_assets(
    client: TestClient, cv_pdf: Path, path: str
) -> None:
    """NFR-7: skip link, main landmark, labelled nav; FR-31: no external URL."""
    _stored(client, cv_pdf)
    text = client.get(path).text
    for needle in ('class="skip"', '<main id="main"', 'aria-label="Main navigation"', 'lang="en"'):
        assert needle in text
    assert "http://" not in text.replace("http://127.0.0.1", "")
    assert "https://" not in text
    assert " style=" not in text
    assert " onclick=" not in text
