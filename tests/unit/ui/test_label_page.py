"""SPEC-005 FR-4, FR-5, NFR-12 (AC-4): the labelling page is blind, CSRF-protected, gated by a
flag, keyboard operable, and calls the same service functions as the CLI."""

import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from label_env import LabelEnv, MakeEnv, env_factory
from odyssean.config.settings import Settings, UISettings
from odyssean.evals.service import read_records
from odyssean.ui.app import create_app
from ui_helpers import csrf_token

BASE = "http://127.0.0.1:8765"
TELLS = ("cluster", "similarity", "score", "retrieval", "bm25", "suggest", "predicted")
Build = Callable[..., tuple[TestClient, LabelEnv]]


@pytest.fixture
def make_env(tmp_path: Path) -> MakeEnv:
    return env_factory(tmp_path)


@pytest.fixture
def build(make_env: MakeEnv) -> Iterator[Build]:
    clients: list[TestClient] = []

    def make(
        *, flag: bool = True, set_name: str = "postings", **kw: object
    ) -> tuple[TestClient, LabelEnv]:
        env = make_env(set_name=set_name, **kw)
        settings = Settings(_env_file=None, data_dir=env.data_dir, features={"labelling": flag})
        app = create_app(UISettings(), app_settings=settings)
        app.state.label_rubric = env.rubric
        client = TestClient(app, base_url=BASE)
        clients.append(client)
        return client, env

    yield make
    for client in clients:
        client.close()


def test_blind_csrf_flag_and_cli_parity(build: Build) -> None:
    """AC-4: blind page, CSRF 403, flag off hides routes, 422 without a choice."""
    client, env = build(count=2)
    page = client.get("/label/postings")
    assert page.status_code == 200
    body = page.text
    assert "Synthetic posting number 0-0." in body
    for tell in TELLS:
        assert tell not in body.lower()
    assert not re.search(r"\b(checked|selected)\b", body, re.IGNORECASE)

    token = csrf_token(client, "/label/postings")
    no_token = client.post("/label/postings", data={"item_id": "item-0", "action": "skip"})
    assert no_token.status_code == 403

    empty = client.post(
        "/label/postings", data={"csrf_token": token, "item_id": "item-0", "action": "save"}
    )
    assert empty.status_code == 422
    assert "choose a value" in empty.text
    assert read_records(env.data_dir, "postings") == []

    saved = client.post(
        "/label/postings",
        data={
            "csrf_token": token,
            "item_id": "item-0",
            "action": "save",
            "role_family": "unsure",
            "seniority": "mid",
            "salary_mode": "not_stated",
        },
        follow_redirects=False,
    )
    assert saved.status_code == 303
    (record,) = read_records(env.data_dir, "postings")
    assert record.labels == {
        "role_family": "unsure",
        "seniority": "mid",
        "salary": {"stated": False},
    }
    skipped = client.post(
        "/label/postings",
        data={"csrf_token": token, "item_id": "item-1", "action": "skip"},
        follow_redirects=False,
    )
    assert skipped.status_code == 303
    assert "nothing left" in client.get("/label/postings").text.lower()

    off, _ = build(flag=False)
    assert off.get("/label").status_code == 404
    assert off.get("/label/postings").status_code == 404
    assert client.get("/label/not-a-set").status_code == 404


def test_form_is_keyboard_operable_and_has_no_preselection(build: Build) -> None:
    """NFR-12: native radio groups in fieldsets with legends, labelled, none pre-chosen."""
    client, _ = build(count=1)
    html = client.get("/label/postings").text
    assert html.count("<fieldset") >= 3  # role family, seniority, pay
    assert html.count("<legend") == html.count("<fieldset")
    radios = re.findall(r"<input[^>]*type=\"radio\"[^>]*>", html)
    assert len(radios) > 10
    assert all("checked" not in r and "selected" not in r for r in radios)
    ids = re.findall(r'id="([^"]+)"', "".join(radios))
    assert all(f'for="{radio_id}"' in html for radio_id in ids)
    assert 'name="action" value="skip"' in html
    assert "tabindex" not in html.replace('tabindex="-1"', "")


def test_pairs_and_relevance_pages(build: Build) -> None:
    """FR-4: pairs show two postings, relevance a persona summary and a posting; no tells."""
    client, _ = build(set_name="pairs", count=1)
    page = client.get("/label/pairs").text
    assert "Posting A" in page
    assert "Posting B" in page
    assert 'name="duplicate"' in page
    rel, _ = build(set_name="relevance", count=1)
    text = rel.get("/label/relevance").text
    assert "CV summary" in text
    assert 'name="grade"' in text


def test_unavailable_text_offers_only_skip(build: Build) -> None:
    """FR-3: with the text gone the page says so and offers no label controls."""
    client, env = build(count=1)
    (env.data_dir / "eval" / "postings" / "postings.jsonl").unlink()
    page = client.get("/label/postings").text
    assert "unavailable" in page
    assert 'type="radio"' not in page
    assert 'name="action" value="skip"' in page
