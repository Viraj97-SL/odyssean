"""Agents are a layer below the CLI: no module under odyssean.agents imports odyssean.cli,
directly or through another odyssean module it imports (FR-45, T-63)."""

import ast
import importlib.util
from pathlib import Path

import odyssean.agents

ROOT = Path(odyssean.agents.__file__).parent


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
    return names


def _module_path(name: str) -> Path | None:
    if not name.startswith("odyssean"):
        return None
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return None
    return Path(spec.origin) if spec and spec.origin and spec.origin.endswith(".py") else None


def _is_cli(name: str) -> bool:
    return name == "odyssean.cli" or name.startswith("odyssean.cli.")


def test_agents_never_reach_the_cli_package() -> None:
    sources = sorted(ROOT.rglob("*.py"))
    assert sources
    seen: set[Path] = set()
    stack = list(sources)
    while stack:
        path = stack.pop()
        if path in seen:
            continue
        seen.add(path)
        for name in _imports(path):
            assert not _is_cli(name), f"{path.name} imports {name}"
            target = _module_path(name)
            if target is not None:
                stack.append(target)
