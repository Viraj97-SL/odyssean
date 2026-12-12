"""FR-38, NFR-6, C01: the cv/ml/ui extras stay out of the base install and the lock resolves."""

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCLING_ENV = REPO_ROOT / "tools" / "docling-env"
HEAVY_MODULES = (
    "pdfplumber",
    "docx",
    "presidio_analyzer",
    "gliner",
    "sentence_transformers",
    "torch",
    "bm25s",
    "fastapi",
    "uvicorn",
    "jinja2",
    "multipart",
    "docling",
)
IMPORT_PROBE = (
    "import sys\n"
    "import atalanta\n"
    "import atalanta.cli.app\n"
    f"heavy = {HEAVY_MODULES!r}\n"
    "loaded = sorted(m for m in heavy if m in sys.modules)\n"
    "print(','.join(loaded))\n"
)


def test_base_import_has_no_cv_ml_ui_modules() -> None:
    """FR-38/NFR-6: importing the package and the CLI loads no cv, ml or ui dependency."""
    result = subprocess.run(  # noqa: S603 (fixed argv, no shell)
        [sys.executable, "-I", "-c", IMPORT_PROBE],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert result.stdout.strip() == ""


def _pyproject(path: Path) -> dict[str, object]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def test_extras_declared_and_base_dependencies_unchanged() -> None:
    """C01: cv, ml and ui are optional extras; none of their packages is a base dependency."""
    project = _pyproject(REPO_ROOT / "pyproject.toml")["project"]
    assert isinstance(project, dict)
    extras = project["optional-dependencies"]
    assert {"cv", "ml", "ui"} <= set(extras)
    base = " ".join(project["dependencies"]).lower()
    for name in ("pdfplumber", "gliner", "sentence-transformers", "fastapi", "torch", "docling"):
        assert name not in base


def test_docling_not_in_main_extras() -> None:
    """C01 spike: docling-core pins typer<0.28, so Docling lives in its own environment."""
    project = _pyproject(REPO_ROOT / "pyproject.toml")["project"]
    assert isinstance(project, dict)
    everything = " ".join(
        dep for deps in project["optional-dependencies"].values() for dep in deps
    ).lower()
    assert "docling" not in everything
    isolated = _pyproject(DOCLING_ENV / "pyproject.toml")["project"]
    assert isinstance(isolated, dict)
    assert any(dep.startswith("docling-slim") for dep in isolated["dependencies"])
    assert not any("typer" in dep for dep in isolated["dependencies"])


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv not installed")
@pytest.mark.parametrize("root", [REPO_ROOT, DOCLING_ENV], ids=["main", "docling-env"])
def test_lock_resolves_all_extras(root: Path) -> None:
    """C01: `uv lock --check` passes for the main project (all extras) and the Docling env."""
    uv = shutil.which("uv")
    assert uv is not None
    result = subprocess.run(  # noqa: S603 (fixed argv, no shell)
        [uv, "lock", "--check"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-500:]
