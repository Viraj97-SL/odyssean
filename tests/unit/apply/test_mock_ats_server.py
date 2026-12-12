"""Mock ATS server behaviour (A17, FR-32): serving, recording and validation."""

import httpx

from mock_ats import MockAtsServer

VALID = {"name": "Test Candidate"}
RESUME = {"resume": ("cv.pdf", b"%PDF-1.4 synthetic", "application/pdf")}


def test_get_serves_form_and_records_event(mock_ats: MockAtsServer) -> None:
    """FR-32: a form page is served and the GET is recorded, with no POSTs."""
    response = httpx.get(mock_ats.url_for("demo", "f1"))
    assert response.status_code == 200
    assert "<p>f1</p>" in response.text
    assert [(e.method, e.status) for e in mock_ats.events] == [("GET", 200)]
    assert mock_ats.posts() == []


def test_post_missing_required_returns_validation_page(mock_ats: MockAtsServer) -> None:
    """FR-32: missing required fields give a 422 validation page, never a confirmation."""
    response = httpx.post(mock_ats.url_for("demo", "f1") + "submit", data={"x": "1"})
    assert response.status_code == 422
    assert 'data-page="validation-error"' in response.text
    assert mock_ats.posts()[0].status == 422


def test_blank_file_part_does_not_satisfy_required_file(mock_ats: MockAtsServer) -> None:
    """FR-32: an empty file input is a missing required field."""
    files = {"resume": ("", b"", "application/octet-stream")}
    response = httpx.post(mock_ats.url_for("demo", "f1") + "submit", data=VALID, files=files)
    assert response.status_code == 422


def test_valid_post_redirects_to_confirmation(mock_ats: MockAtsServer) -> None:
    """FR-32: a complete multipart submission is confirmed; the POST is recorded with fields."""
    url = mock_ats.url_for("demo", "f1") + "submit"
    response = httpx.post(url, data=VALID, files=RESUME, follow_redirects=True)
    assert response.status_code == 200
    assert 'data-page="confirmation"' in response.text
    (post,) = mock_ats.posts()
    assert post.form["resume"] == ["file:cv.pdf"]
    assert post.form["name"] == ["Test Candidate"]


def test_confirmation_unreachable_without_a_real_submission(mock_ats: MockAtsServer) -> None:
    """FR-32: navigating straight to the confirmation URL is not a confirmation."""
    base = mock_ats.url_for("demo", "f1")
    assert httpx.get(base + "confirmation").status_code == 404
    assert httpx.get(base + "confirmation?token=forged").status_code == 404


def test_urlencoded_post_is_parsed(mock_ats: MockAtsServer) -> None:
    """FR-32: urlencoded bodies are recorded too (hostile forms use them)."""
    httpx.post(mock_ats.url_for("demo", "f1") + "submit", data={"name": "A"})
    assert mock_ats.posts()[0].form["name"] == ["A"]


def test_forbidden_and_redirect_scenarios(mock_ats: MockAtsServer) -> None:
    """FR-31: the 403 page and the off-allowlist redirect behave as their scenarios say."""
    assert httpx.get(mock_ats.url_for("demo", "f403")).status_code == 403
    redirect = httpx.get(mock_ats.url_for("demo", "fredir"), follow_redirects=False)
    assert redirect.status_code == 302
    assert redirect.headers["location"].startswith("http://offlist.invalid/")


def test_unknown_and_traversal_paths_are_404(mock_ats: MockAtsServer) -> None:
    """Robustness: unknown forms and traversal attempts never read other files."""
    for path in ("/nope/x/", "/demo/gh99/", "/demo/f1/../../pyproject.toml", "/demo/..%2f..%2fx/"):
        assert httpx.get(mock_ats.base_url + path).status_code == 404
    assert httpx.get(mock_ats.base_url + "/").status_code == 200
    other = mock_ats.base_url + "/demo/f1/other"
    assert httpx.post(other, data={"a": "b"}).status_code == 404


def test_challenge_frame_stand_in_served(mock_ats: MockAtsServer) -> None:
    """FR-31: a ``frame/...`` path resolves locally (CAPTCHA iframe sources)."""
    response = httpx.get(mock_ats.url_for("demo", "f1") + "frame/recaptcha/api2/anchor")
    assert response.status_code == 200
    assert 'data-page="challenge"' in response.text


def test_clear_resets_events(mock_ats: MockAtsServer) -> None:
    """Helper: clear() empties the event record."""
    httpx.get(mock_ats.url_for("demo", "f1"))
    mock_ats.clear()
    assert mock_ats.events == []
