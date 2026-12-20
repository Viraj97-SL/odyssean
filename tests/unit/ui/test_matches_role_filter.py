"""SPEC-006 FR-22: the role filter on the matches page follows the role scope."""

import html
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from odyssean.config.settings import Settings, UISettings
from odyssean.domain.job import AI_ML_TAXONOMY, RoleFamily
from odyssean.domain.role_scope import role_family_label
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job_enrichment
from odyssean.ui.app import create_app

BASE = "http://127.0.0.1:8765"
Pair = tuple[TestClient, Settings]
OPTION = re.compile(r'<option value="([a-z_]*)"[^>]*>([^<]*)</option>')


def _set_family(settings: Settings, job_id: str, family: str) -> None:
    engine = create_db_engine(settings)
    with engine.begin() as conn:
        conn.execute(
            update(job_enrichment)
            .where(job_enrichment.c.job_id == job_id)
            .values(role_family=family)
        )
    engine.dispose()


def _family_options(page: str) -> dict[str, str]:
    block = page.split('id="match-family"', 1)[1].split("</select>", 1)[0]
    return {value: html.unescape(label) for value, label in OPTION.findall(block)}


@pytest.fixture
def it_client(matched_client: Pair) -> Iterator[Pair]:
    """The matched store with `j-other` reclassified as a network role, under the `it` scope."""
    _, settings = matched_client
    _set_family(settings, "j-other", "network_engineer")
    widened = Settings(_env_file=None, data_dir=settings.data_dir, role_scope="it")
    app = create_app(UISettings(), app_settings=widened)
    with TestClient(app, base_url=BASE) as client:
        yield client, widened


@pytest.fixture
def ai_ml_client(matched_client: Pair) -> Iterator[Pair]:
    """The matched store under the `ai_ml` scope, set explicitly (the default is `it`)."""
    _, settings = matched_client
    narrow = Settings(_env_file=None, data_dir=settings.data_dir, role_scope="ai_ml")
    app = create_app(UISettings(), app_settings=narrow)
    with TestClient(app, base_url=BASE) as client:
        yield client, narrow


def test_the_ai_ml_scope_offers_the_original_families(ai_ml_client: Pair) -> None:
    """FR-22: under `ai_ml` the dropdown lists the eight original families, readably."""
    client, _ = ai_ml_client
    options = _family_options(client.get("/matches").text)
    assert options.pop("") == "All role families"
    assert options == {f.value: role_family_label(f) for f in AI_ML_TAXONOMY}


def test_the_it_scope_offers_every_family_with_a_readable_label(it_client: Pair) -> None:
    """FR-22: under `it` the dropdown lists the IT families too."""
    client, _ = it_client
    options = _family_options(client.get("/matches").text)
    assert options.pop("") == "All role families"
    assert options == {f.value: role_family_label(f) for f in RoleFamily}
    assert options["devops_sre"] == "DevOps / SRE / platform"
    assert list(options)[-1] == "other"


def test_the_role_filter_narrows_the_ranked_list(it_client: Pair) -> None:
    """FR-22: choosing a family keeps only its postings and stays chosen."""
    client, _ = it_client
    page = client.get("/matches?family=network_engineer").text
    assert "Engineer j-other" in page
    assert "Engineer j-match" not in page
    assert '<option value="network_engineer" selected>' in page
    assert "No matches to show" in client.get("/matches?family=it_support").text
    both = client.get("/matches").text
    assert "Engineer j-match" in both
    assert "Engineer j-other" in both


def test_an_it_family_is_filtered_as_other_under_the_ai_ml_scope(ai_ml_client: Pair) -> None:
    """FR-22: under `ai_ml` an IT posting is found under Other, as before SPEC-006."""
    client, settings = ai_ml_client
    _set_family(settings, "j-other", "network_engineer")
    page = client.get("/matches?family=other").text
    assert "Engineer j-other" in page
    assert "Engineer j-match" not in page


@pytest.mark.parametrize("family", ["network_engineer", "nonsense", "<script>"])
def test_a_family_outside_the_scope_is_a_validation_error(ai_ml_client: Pair, family: str) -> None:
    """FR-22: the filter accepts only a family the scope offers."""
    client, _ = ai_ml_client
    response = client.get("/matches", params={"family": family})
    assert response.status_code == 400
    assert "<script>" not in response.text


def test_the_marking_forms_keep_the_role_filter(it_client: Pair) -> None:
    """FR-22: saving or dismissing returns to the filtered list."""
    client, _ = it_client
    page = html.unescape(client.get("/matches?family=network_engineer").text)
    assert 'name="back" value="/matches?view=active&family=network_engineer"' in page
