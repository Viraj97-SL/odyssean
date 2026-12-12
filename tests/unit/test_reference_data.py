"""FR-12 (AC-12): bundled ESCO and O*NET extracts carry versions, licences and attribution."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from atalanta.cli import app
from atalanta.reference import loader
from atalanta.reference.loader import (
    ReferenceDataError,
    attribution_footer,
    esco_skills,
    load_manifest,
    onet_occupations,
    onet_software,
    verify_integrity,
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
