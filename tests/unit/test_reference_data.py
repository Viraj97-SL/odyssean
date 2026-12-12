"""FR-12 (AC-12): bundled ESCO and O*NET extracts carry versions, licences and attribution."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from conftest import FakeTime
from odyssean.cli import app
from odyssean.connectors.http.client import HttpClient, SourceClient
from odyssean.domain.errors import ParseError, SourceUnavailable
from odyssean.domain.policy import Publication, SourceTier
from odyssean.reference import loader
from odyssean.reference.loader import (
    ReferenceDataError,
    attribution_footer,
    esco_skills,
    load_manifest,
    onet_occupations,
    onet_software,
    verify_integrity,
)
from odyssean.reference.ons import (
    ONS_ALLOWED_HOSTS,
    ONS_CACHE_NAME,
    ONS_POLICY,
    fetch_ons_series,
    load_cached_series,
    parse_ons_series,
    write_cached_series,
)

MAX_BUNDLE_BYTES = 5 * 1024 * 1024
DATA_DIR = Path(loader.__file__).parent / "data"


def test_attribution_present() -> None:
    """AC-12: every bundled dataset states version, source, licence and attribution."""
    datasets = {d.name: d for d in load_manifest().datasets}
    assert set(datasets) == {"esco", "onet"}
    for dataset in datasets.values():
        assert dataset.version
        assert dataset.source_url.startswith("https://")
        assert dataset.licence == "CC BY 4.0"
        assert dataset.licence_url.startswith("https://creativecommons.org/licenses/by/4.0")
        assert dataset.attribution
        assert dataset.modification_notice
    assert "European Commission" in datasets["esco"].attribution
    assert "USDOL/ETA" in datasets["onet"].attribution
    assert "O*NET" in datasets["onet"].attribution


def test_bundled_files_match_manifest_and_stay_small() -> None:
    """FR-12: checksums match and the bundle is light (under 5 MB)."""
    verify_integrity()
    total = sum(path.stat().st_size for path in DATA_DIR.iterdir())
    assert total < MAX_BUNDLE_BYTES


def test_tampered_file_is_detected(tmp_path: Path) -> None:
    """NFR-2: a modified bundled file fails verification."""
    copy = tmp_path / "data"
    shutil.copytree(DATA_DIR, copy)
    target = copy / "onet_occupations.csv"
    target.write_text(
        target.read_text(encoding="utf-8") + "99-9999.00,Injected\n", encoding="utf-8"
    )
    with pytest.raises(ReferenceDataError, match=r"onet_occupations\.csv"):
        verify_integrity(copy)


def test_loaders_return_typed_rows() -> None:
    """FR-12: the loaders expose ESCO skills and O*NET occupations and technology examples."""
    skills = {s.preferred_label.casefold(): s for s in esco_skills()}
    assert "machine learning" in skills
    assert skills["machine learning"].uri.startswith("http://data.europa.eu/esco/skill/")
    assert "ml" in {a.casefold() for a in skills["machine learning"].alt_labels}
    assert any(o.soc_code == "15-2051.00" for o in onet_occupations())
    pytorch = next(e for e in onet_software() if e.example == "PyTorch")
    assert pytorch.hot_technology is True
    assert pytorch.occupation_count >= 1


def test_footer_names_only_the_datasets_used() -> None:
    """AC-12: the snapshot footer carries the attribution of the datasets whose data is used."""
    footer = attribution_footer(["esco"])
    assert "ESCO" in footer
    assert "O*NET" not in footer
    both = attribution_footer(["onet", "esco"])
    assert "ESCO" in both
    assert "O*NET" in both
    with pytest.raises(ReferenceDataError, match="unknown"):
        attribution_footer(["nope"])


def test_reference_status_command_shows_versions_and_attribution() -> None:
    """AC-12: `reference status` prints versions and attribution strings (exit 0)."""
    result = CliRunner().invoke(app, ["reference", "status"])
    assert result.exit_code == 0
    manifest = load_manifest()
    for dataset in manifest.datasets:
        assert dataset.version in result.output
        assert dataset.licence in result.output
    assert "European Commission" in result.output
    assert "USDOL/ETA" in result.output


# --- T42: ONS vacancy series (FR-12) ----------------------------------------------------------

ONS_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "ons" / "ap2y_lms.json"
ONS_NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
ONS_WINDOW = timedelta(days=7)


class OnsSite:
    def __init__(self, status: int = 200, body: bytes | None = None) -> None:
        self.status = status
        self.body = ONS_FIXTURE.read_bytes() if body is None else body
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        return httpx.Response(self.status, content=self.body)


def _ons_client(site: OnsSite, fake: FakeTime) -> SourceClient:
    shared = HttpClient(
        transport=httpx.MockTransport(site.handler),
        max_attempts=1,
        backoff_base_seconds=0,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    return shared.for_source(
        ONS_POLICY.source_id, ONS_POLICY.rate_limit, allowed_hosts=ONS_ALLOWED_HOSTS
    )


def test_parse_ons_series_reads_points_and_release() -> None:
    series = parse_ons_series(ONS_FIXTURE.read_bytes(), fetched_at=ONS_NOW)
    assert (series.series_id, series.dataset_id) == ("AP2Y", "LMS")
    assert series.title == "UK Vacancies (thousands) - Total"
    assert series.next_release == "15 December 2026"
    assert len(series.monthly) == 14
    latest = series.monthly[-1]
    assert (latest.period, latest.label, latest.value) == ("2026 SEP", "2026 AUG-OCT", 640.0)
    assert series.quarterly[-1].period == "2026 Q3"
    assert series.annual[-1].period == "2025"


def test_parse_ons_series_rejects_a_changed_shape() -> None:
    with pytest.raises(ParseError):
        parse_ons_series(b'{"months": []}', fetched_at=ONS_NOW)
    with pytest.raises(ParseError):
        parse_ons_series(b"<html></html>", fetched_at=ONS_NOW)


async def test_ons_cached_and_attributed(tmp_path: Path, fake_time: FakeTime) -> None:
    """FR-12: fetched once, then served from the cache inside the window; attribution carried."""
    site = OnsSite()
    client = _ons_client(site, fake_time)
    first = await fetch_ons_series(client, tmp_path, now=ONS_NOW, max_age=ONS_WINDOW)
    assert len(site.requests) == 1
    assert (tmp_path / ONS_CACHE_NAME).exists()
    again = await fetch_ons_series(
        client, tmp_path, now=ONS_NOW + timedelta(days=2), max_age=ONS_WINDOW
    )
    assert len(site.requests) == 1, "no second request inside the cache window"
    assert again.monthly == first.monthly
    assert again.stale is False
    for series in (first, again):
        assert "Office for National Statistics" in series.attribution
        assert "Open Government Licence" in series.attribution
    assert load_cached_series(tmp_path) == again.model_copy(update={"stale": False})
    assert "labour.market@ons.gov.uk" not in (tmp_path / ONS_CACHE_NAME).read_text()


async def test_ons_refetches_after_the_window(tmp_path: Path, fake_time: FakeTime) -> None:
    site = OnsSite()
    client = _ons_client(site, fake_time)
    await fetch_ons_series(client, tmp_path, now=ONS_NOW, max_age=ONS_WINDOW)
    await fetch_ons_series(client, tmp_path, now=ONS_NOW + timedelta(days=8), max_age=ONS_WINDOW)
    assert len(site.requests) == 2


async def test_ons_outage_falls_back_to_a_stale_cache(tmp_path: Path, fake_time: FakeTime) -> None:
    await fetch_ons_series(
        _ons_client(OnsSite(), fake_time), tmp_path, now=ONS_NOW, max_age=ONS_WINDOW
    )
    down = _ons_client(OnsSite(status=404), fake_time)
    series = await fetch_ons_series(
        down, tmp_path, now=ONS_NOW + timedelta(days=30), max_age=ONS_WINDOW
    )
    assert series.stale is True
    assert series.monthly[-1].value == 640.0


async def test_ons_outage_without_cache_is_an_error(tmp_path: Path, fake_time: FakeTime) -> None:
    with pytest.raises(SourceUnavailable):
        await fetch_ons_series(
            _ons_client(OnsSite(status=404), fake_time), tmp_path, now=ONS_NOW, max_age=ONS_WINDOW
        )


async def test_ons_parse_error_keeps_the_previous_cache(
    tmp_path: Path, fake_time: FakeTime
) -> None:
    await fetch_ons_series(
        _ons_client(OnsSite(), fake_time), tmp_path, now=ONS_NOW, max_age=ONS_WINDOW
    )
    before = (tmp_path / ONS_CACHE_NAME).read_bytes()
    broken = _ons_client(OnsSite(body=b'{"months": []}'), fake_time)
    with pytest.raises(ParseError):
        await fetch_ons_series(
            broken, tmp_path, now=ONS_NOW + timedelta(days=30), max_age=ONS_WINDOW
        )
    assert (tmp_path / ONS_CACHE_NAME).read_bytes() == before


def test_ons_policy() -> None:
    assert ONS_POLICY.tier is SourceTier.DEFAULT_ON
    assert ONS_POLICY.publication is Publication.AGGREGATE_OK
    assert frozenset({"www.ons.gov.uk"}) == ONS_ALLOWED_HOSTS
    assert "Office for National Statistics" in ONS_POLICY.attribution


def test_load_cached_series_ignores_a_corrupt_file(tmp_path: Path) -> None:
    (tmp_path / ONS_CACHE_NAME).write_text("not json", encoding="utf-8")
    assert load_cached_series(tmp_path) is None


def test_reference_status_shows_the_cached_ons_series(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-12: ONS version and attribution appear once the series has been fetched."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    before = CliRunner().invoke(app, ["reference", "status"])
    assert "ONS vacancy series: not fetched yet" in before.output
    series = parse_ons_series(ONS_FIXTURE.read_bytes(), fetched_at=ONS_NOW)
    write_cached_series(tmp_path / "data" / "reference", series)
    after = CliRunner().invoke(app, ["reference", "status"])
    assert after.exit_code == 0
    assert "AP2Y" in after.output
    assert "17 November 2026" in after.output
    assert "Office for National Statistics" in after.output


def test_relations_attribution_and_integrity() -> None:
    """FR-24, C43: the ESCO skill-to-skill relations are bundled, attributed and consistent."""
    from odyssean.reference.loader import ESCO_RELATION_TYPES, esco_relations

    esco = next(d for d in load_manifest().datasets if d.name == "esco")
    assert "esco_relations.csv" in esco.files
    assert "relations" in esco.modification_notice.lower()
    verify_integrity()
    relations = esco_relations()
    assert relations, "the extract should hold at least one relation"
    sources = {s.uri for s in esco_skills()}
    assert {r.source_uri for r in relations} <= sources
    assert {r.relation for r in relations} <= set(ESCO_RELATION_TYPES)
    keys = [(r.source_uri, r.relation, r.target_uri) for r in relations]
    assert len(keys) == len(set(keys))
    assert all(r.target_uri.startswith("http://data.europa.eu/esco/skill/") for r in relations)
