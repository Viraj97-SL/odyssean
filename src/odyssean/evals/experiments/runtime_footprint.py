"""Size, import time and dependency cost of a runtime arm (EXP-022 metrics 4, 5 and 6).

Code size counts non-blank, non-comment lines of the arm's own module (docstrings count, tests
do not). Import time is the median of cold `python -X importtime` imports. Added packages are the
distributions that `uv.lock` pulls in for the arm's extra and not already for the base install.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import statistics
import subprocess
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

IMPORT_RUNS: Final = 20
MICROSECONDS_PER_MS: Final = 1000
BYTES_PER_MIB: Final = 1024 * 1024
ROOT_PACKAGE: Final = "odyssean"
ARM_MODULES: Final = {
    "hand-written": "odyssean.agents.loop",
    "pydantic-ai": "odyssean.agents.pydanticai_runtime",
}
ARM_EXTRAS: Final = {"hand-written": None, "pydantic-ai": "agents-pydanticai"}


class FootprintError(Exception):
    """A footprint figure could not be measured."""


@dataclass(frozen=True)
class Footprint:
    code_lines: int
    import_ms: float
    added_packages: int
    added_package_names: tuple[str, ...]
    install_mib: float
    not_installed: int  # added packages missing here (marker-gated), so install_mib is a floor


def count_code_lines(path: Path) -> int:
    """Non-blank lines that do not start with `#`."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return sum(1 for line in lines if line.strip() and not line.lstrip().startswith("#"))


def module_path(module: str) -> Path:
    """Where a module's source lives, found without importing it."""
    spec = importlib.util.find_spec(module)
    if spec is None or spec.origin is None:
        raise FootprintError(f"cannot locate module {module}")
    return Path(spec.origin)


def _import_us_once(module: str) -> int:
    """Cumulative microseconds `-X importtime` reports for `module` in a fresh interpreter."""
    done = subprocess.run(  # noqa: S603 - fixed interpreter, module name from a closed table
        [sys.executable, "-X", "importtime", "-c", f"import {module}"],
        capture_output=True,
        text=True,
        check=False,
    )
    for line in reversed(done.stderr.splitlines()):
        parts = [p.strip() for p in line.removeprefix("import time:").split("|")]
        if len(parts) == 3 and parts[2] == module and parts[1].isdigit():
            return int(parts[1])
    raise FootprintError(f"no import time reported for {module}")


def median_import_ms(
    module: str, *, runs: int | None = None, once: Callable[[str], int] = _import_us_once
) -> float:
    """Median of `runs` (default `IMPORT_RUNS`, the pre-registered 20) cold imports, in ms."""
    count = IMPORT_RUNS if runs is None else runs
    return statistics.median(once(module) for _ in range(count)) / MICROSECONDS_PER_MS


def _normal(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def _closure(roots: list[str], packages: dict[str, dict[str, Any]]) -> set[str]:
    seen: set[str] = set()
    todo = [_normal(r) for r in roots]
    while todo:
        name = todo.pop()
        if name in seen or name not in packages:
            continue
        seen.add(name)
        todo.extend(_normal(d["name"]) for d in packages[name].get("dependencies", []))
    return seen


def added_by_extra(lock_file: Path, extra: str) -> list[str]:
    """Distributions `uv.lock` adds for `extra` beyond the base install, sorted."""
    try:
        data = tomllib.loads(lock_file.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise FootprintError(f"cannot read {lock_file}") from exc
    packages = {_normal(p["name"]): p for p in data.get("package", [])}
    root = packages.get(ROOT_PACKAGE)
    if root is None:
        raise FootprintError(f"{lock_file} has no {ROOT_PACKAGE} package")
    base = _closure([d["name"] for d in root.get("dependencies", [])], packages)
    wanted = [d["name"] for d in root.get("optional-dependencies", {}).get(extra, [])]
    if not wanted:
        raise FootprintError(f"{lock_file} lists no extra {extra!r}")
    return sorted(_closure(wanted, packages) - base)


def installed_mib(names: list[str]) -> tuple[float, int]:
    """(installed MiB of the distributions found here, how many names are not installed)."""
    total, missing = 0, 0
    for name in names:
        try:
            files = importlib.metadata.distribution(name).files or []
        except importlib.metadata.PackageNotFoundError:
            missing += 1
            continue
        paths = [Path(str(f.locate())) for f in files]
        total += sum(p.stat().st_size for p in paths if p.is_file())
    return total / BYTES_PER_MIB, missing


def measure_footprint(
    arm: str,
    lock_file: Path,
    *,
    runs: int | None = None,
    once: Callable[[str], int] = _import_us_once,
) -> Footprint:
    module = ARM_MODULES[arm]
    extra = ARM_EXTRAS[arm]
    added = added_by_extra(lock_file, extra) if extra else []
    size, missing = installed_mib(added)
    return Footprint(
        code_lines=count_code_lines(module_path(module)),
        import_ms=median_import_ms(module, runs=runs, once=once),
        added_packages=len(added),
        added_package_names=tuple(added),
        install_mib=size,
        not_installed=missing,
    )
