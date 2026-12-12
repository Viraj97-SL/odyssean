"""NFR-6/NFR-7: one import root (LEARNINGS dual-import gotcha)."""

import importlib
from pathlib import Path

import atalanta

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_single_import_root() -> None:
    """The package imports as `atalanta` only; a `src.atalanta` path must not resolve."""
    assert importlib.import_module("atalanta") is atalanta
    assert Path(atalanta.__file__ or "").resolve().is_relative_to(REPO_ROOT / "src")
    assert not (REPO_ROOT / "src" / "__init__.py").exists()
    try:
        importlib.import_module("src.atalanta")
    except ImportError:
        return
    raise AssertionError("src.atalanta must not be importable (dual import path)")


def test_py_typed_marker_present() -> None:
    """PEP 561 marker ships with the package."""
    assert (Path(atalanta.__file__ or "").parent / "py.typed").is_file()


def test_version_exposed() -> None:
    assert isinstance(atalanta.__version__, str)
