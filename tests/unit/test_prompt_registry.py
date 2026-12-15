"""FR-28, AC-28: prompts are versioned files; the loader returns text and a stable SHA-256."""

import ast
import hashlib
from pathlib import Path

import pytest

from odyssean.prompts.loader import (
    PROMPT_FILE_PATTERN,
    PromptRegistry,
    UnknownPromptError,
    default_registry,
)


@pytest.fixture
def registry(tmp_path: Path) -> PromptRegistry:
    (tmp_path / "classify.v1.md").write_bytes(b"Classify the posting.\r\nReturn JSON.\n")
    (tmp_path / "classify.v2.md").write_bytes(b"Classify v2.\n")
    (tmp_path / "README.md").write_text("not a prompt", encoding="utf-8")
    return PromptRegistry(tmp_path)


def test_hash_stable_unknown_refused(registry: PromptRegistry) -> None:
    """FR-28: text and hash are stable (line endings normalised); unknown refs are refused."""
    first = registry.load("classify", 1)
    again = registry.load("classify", 1)
    assert first == again
    assert first.text == "Classify the posting.\nReturn JSON.\n"
    assert first.sha256 == hashlib.sha256(first.text.encode("utf-8")).hexdigest()
    assert registry.load("classify", 2).sha256 != first.sha256
    for name, version in (("missing", 1), ("classify", 3), ("README", 1)):
        with pytest.raises(UnknownPromptError):
            registry.load(name, version)


@pytest.mark.parametrize("name", ["../secret", "a/b", "A", "", "x.v1", "has space"])
def test_unsafe_names_refused(registry: PromptRegistry, name: str) -> None:
    with pytest.raises(UnknownPromptError):
        registry.load(name, 1)


@pytest.mark.parametrize("version", [0, -1])
def test_non_positive_version_refused(registry: PromptRegistry, version: int) -> None:
    with pytest.raises(UnknownPromptError):
        registry.load("classify", version)


def test_listing_ignores_non_prompt_files(registry: PromptRegistry) -> None:
    assert registry.available() == [("classify", 1), ("classify", 2)]


def test_every_packaged_prompt_loads_with_a_stable_hash() -> None:
    registry = default_registry()
    for name, version in registry.available():
        assert PROMPT_FILE_PATTERN.fullmatch(f"{name}.v{version}.md")
        assert registry.load(name, version).sha256 == registry.load(name, version).sha256


# ---- FR-28, AC-28: no inline prompt reaches the model ------------------------------------------

_SRC = Path(__file__).resolve().parents[2] / "src" / "odyssean"
_CALLS = {"complete": 0, "try_complete": 0, "guarded_complete": 1}  # name -> prompt argument index
_LONG_TEXT = 150  # a module-level string this long, beside a model call, is a prompt


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else None


def _is_inline(expr: ast.expr, assigned: dict[str, ast.expr], depth: int = 0) -> bool:
    """True when `expr` builds a prompt out of string literals instead of a prompt file."""
    if isinstance(expr, ast.Constant):
        return isinstance(expr.value, str)
    if isinstance(expr, ast.JoinedStr):
        return True
    if isinstance(expr, ast.BinOp):
        return _is_inline(expr.left, assigned, depth) or _is_inline(expr.right, assigned, depth)
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
        return expr.func.attr in {"format", "join"} and _is_inline(expr.func.value, assigned, depth)
    if isinstance(expr, ast.Name) and depth < 3 and expr.id in assigned:
        return _is_inline(assigned[expr.id], assigned, depth + 1)
    return False


def _assignments(func: ast.AST) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in ast.walk(func):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                found[target.id] = node.value
    return found


def _inline_calls(tree: ast.Module) -> list[int]:
    lines: list[int] = []
    scopes: list[ast.AST] = [
        n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
    ] + [tree]
    for scope in scopes:
        assigned = _assignments(scope)
        for node in ast.walk(scope):
            if not isinstance(node, ast.Call):
                continue
            index = _CALLS.get(_call_name(node) or "")
            if (
                index is not None
                and len(node.args) > index
                and _is_inline(node.args[index], assigned)
            ):
                lines.append(node.lineno)
    return sorted(set(lines))


def _long_module_strings(tree: ast.Module) -> list[str]:
    names: list[str] = []
    for node in tree.body:
        value = node.value if isinstance(node, ast.Assign | ast.AnnAssign) else None
        if (
            isinstance(value, ast.Constant)
            and isinstance(value.value, str)
            and len(value.value) >= _LONG_TEXT
        ):
            names.append(ast.unparse(node)[:40])
    return names


def _talks_to_a_model(tree: ast.Module) -> bool:
    return any(isinstance(n, ast.Call) and _call_name(n) in _CALLS for n in ast.walk(tree)) or any(
        isinstance(n, ast.FunctionDef) and "prompt" in n.name for n in ast.walk(tree)
    )


def test_no_inline_prompts() -> None:
    """FR-28, AC-28: no `complete` call takes a literal prompt, and no module that talks to a
    model keeps its instructions in a long module-level string."""
    offenders: list[str] = []
    for path in sorted(_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(_SRC).as_posix()
        offenders += [f"{rel}:{line} inline prompt argument" for line in _inline_calls(tree)]
        if _talks_to_a_model(tree):
            offenders += [f"{rel}: long string {n}" for n in _long_module_strings(tree)]
    assert offenders == []


def test_inline_detector_catches_literals() -> None:
    """The detector itself: literals, f-strings, `.format` and locals built from them are found."""
    bad = ast.parse(
        "async def f(c, x):\n"
        "    await c.complete('hello')\n"
        "    await c.complete(f'hi {x}')\n"
        "    await c.try_complete('a {}'.format(x))\n"
        "    p = 'a' + x\n"
        "    await guarded_complete(c, p)\n"
        "async def g(c, prompt):\n"
        "    await c.complete(prompt)\n"
        "    await c.complete(build(prompt))\n"
    )
    assert _inline_calls(bad) == [2, 3, 4, 6]
