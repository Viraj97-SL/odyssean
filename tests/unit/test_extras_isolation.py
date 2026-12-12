"""A01 (FR-7, FR-25, NFR-6): Playwright lives only in the `apply` extra; base import is clean."""

import subprocess
import sys
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"
FORBIDDEN_IN_APPLY = ("langgraph", "stealth", "undetected", "cloak", "httpcloak", "2captcha")


def test_base_import_has_no_playwright_or_langgraph() -> None:
    """NFR-6: importing the package and the CLI loads neither playwright nor langgraph."""
    code = (
        "import sys\n"
        "import atalanta\n"
        "import atalanta.cli\n"
        "bad = sorted(m for m in sys.modules if m.split('.')[0] in {'playwright', 'langgraph'})\n"
        "print(bad)\n"
        "sys.exit(1 if bad else 0)\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed argv, our own interpreter
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _project() -> dict[str, object]:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]  # type: ignore[no-any-return]


def test_playwright_only_in_apply_extra() -> None:
    """NFR-6: base dependencies exclude playwright; the apply extra pins it."""
    project = _project()
    base = [str(d).lower() for d in project["dependencies"]]  # type: ignore[attr-defined]
    extras: dict[str, list[str]] = project["optional-dependencies"]  # type: ignore[assignment]
    assert not any(d.startswith("playwright") for d in base)
    for name, deps in extras.items():
        has = any(d.lower().startswith("playwright") for d in deps)
        assert has == (name == "apply"), name


def test_apply_extra_has_no_langgraph_or_stealth() -> None:
    """FR-7, FR-25: the apply extra holds no langgraph and no stealth or solver packages."""
    extras: dict[str, list[str]] = _project()["optional-dependencies"]  # type: ignore[assignment]
    joined = " ".join(extras["apply"]).lower()
    assert not [word for word in FORBIDDEN_IN_APPLY if word in joined]
