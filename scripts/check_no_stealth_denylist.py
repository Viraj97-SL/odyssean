"""Fail on stealth, solver, fingerprint, proxy and init-script use (FR-7, AC-7, THREAT_MODEL T-47).

Checks `uv.lock`, `pyproject.toml` and, by AST, the Python source under `src/` and `scripts/`.
Strings in docstrings and comments are ignored; code identifiers, keyword arguments and string
constants are not. Browser-launch rules (user agent, proxy, init scripts, custom executables)
apply to `src/atalanta/apply/` only, because the HTTP client legitimately sets an identifying
User-Agent. Stdlib only; this file is the one place the banned names may appear.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parents[1]
SELF: Final = Path(__file__).resolve()
APPLY_DIR: Final = ("src", "atalanta", "apply")

BANNED_PACKAGES: Final = frozenset(
    {
        "playwright-stealth",
        "undetected-playwright",
        "undetected-chromedriver",
        "patchright",
        "rebrowser-playwright",
        "camoufox",
        "cloakbrowser",
        "httpcloak",
        "selenium-stealth",
        "pyppeteer-stealth",
        "curl-cffi",
        "tls-client",
        "2captcha-python",
        "anticaptchaofficial",
        "python-anticaptcha",
        "capsolver",
        "capmonster-python",
        "nopecha",
        "fake-useragent",
        "browserforge",
    }
)
BANNED_NAME_PARTS: Final = ("stealth", "undetected", "anticaptcha", "2captcha", "captcha-solver")

BANNED_MODULES: Final = frozenset(
    {
        "playwright_stealth",
        "undetected_playwright",
        "undetected_chromedriver",
        "patchright",
        "rebrowser_playwright",
        "camoufox",
        "cloakbrowser",
        "httpcloak",
        "selenium_stealth",
        "curl_cffi",
        "tls_client",
        "twocaptcha",
        "anticaptchaofficial",
        "python_anticaptcha",
        "capsolver",
        "nopecha",
        "fake_useragent",
        "browserforge",
    }
)
# String constants banned everywhere (JS masking, solver endpoints, automation-flag switches).
GLOBAL_STRINGS: Final = re.compile(
    r"\bwebdriver\b|navigator\s*\.\s*(?:plugins|languages|hardwareConcurrency)"
    r"|defineProperty\s*\(\s*navigator"
    r"|AutomationControlled|--disable-blink-features|--enable-automation"
    r"|2captcha\.com|anti-captcha\.com|capsolver\.com|capmonster\.cloud|nopecha\.com",
    re.IGNORECASE,
)
# Banned in the apply package only.
APPLY_STRINGS: Final = re.compile(
    r"--user-agent|--proxy-server|--proxy-bypass|^user-agent$", re.IGNORECASE
)
APPLY_KEYWORDS: Final = frozenset(
    {"user_agent", "proxy", "executable_path", "ignore_default_args", "extra_http_headers"}
)
APPLY_NAMES: Final = re.compile(
    r"add_init_script|addInitScript|init_script|set_user_agent|setUserAgent|override_user_agent"
    r"|ProxySettings|executablePath|ignoreDefaultArgs",
)


def _norm(name: str) -> str:
    return name.lower().replace("_", "-")


def _banned_package(name: str) -> bool:
    norm = _norm(name)
    return norm in BANNED_PACKAGES or any(part in norm for part in BANNED_NAME_PARTS)


def lock_problems(lock_text: str) -> list[str]:
    packages: list[dict[str, Any]] = tomllib.loads(lock_text).get("package", [])
    return [
        f"uv.lock: {pkg['name']} is a denylisted package (FR-7)"
        for pkg in packages
        if _banned_package(pkg["name"])
    ]


def pyproject_problems(text: str) -> list[str]:
    data = tomllib.loads(text)
    project = data.get("project", {})
    specs: list[str] = list(project.get("dependencies", []))
    for deps in project.get("optional-dependencies", {}).values():
        specs.extend(deps)
    for deps in data.get("dependency-groups", {}).values():
        specs.extend(d for d in deps if isinstance(d, str))
    problems = []
    for spec in specs:
        match = re.match(r"[A-Za-z0-9._-]+", spec)
        if match and _banned_package(match.group(0)):
            problems.append(f"pyproject.toml: {match.group(0)} is a denylisted package (FR-7)")
    return problems


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            body = node.body
            first = body[0] if body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                ids.add(id(first.value))
    return ids


def _node_problems(node: ast.AST, in_apply: bool, docstrings: set[int]) -> list[str]:
    found: list[str] = []
    if isinstance(node, ast.Import):
        found += [f"import {a.name}" for a in node.names if a.name.split(".")[0] in BANNED_MODULES]
    elif isinstance(node, ast.ImportFrom):
        if (node.module or "").split(".")[0] in BANNED_MODULES:
            found.append(f"import from {node.module}")
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        banned = GLOBAL_STRINGS.search(node.value) or (
            in_apply and APPLY_STRINGS.search(node.value.strip())
        )
        if id(node) not in docstrings and banned:
            found.append(f"string {node.value[:40]!r}")
    elif in_apply and isinstance(node, ast.keyword) and node.arg in APPLY_KEYWORDS:
        found.append(f"keyword {node.arg}=")
    elif in_apply and isinstance(node, ast.Attribute | ast.Name):
        name = node.attr if isinstance(node, ast.Attribute) else node.id
        if APPLY_NAMES.search(name):
            found.append(f"name {name}")
    return found


def source_problems(label: str, code: str, *, in_apply: bool) -> list[str]:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"{label}: cannot parse ({exc.msg}); denylist cannot be verified"]
    docstrings = _docstring_ids(tree)
    problems: list[str] = []
    for node in ast.walk(tree):
        for hit in _node_problems(node, in_apply, docstrings):
            line = getattr(node, "lineno", 0)
            problems.append(f"{label}:{line}: denylisted {hit} (FR-7)")
    return problems


def tree_problems(root: Path) -> list[str]:
    problems: list[str] = []
    lock = root / "uv.lock"
    if lock.is_file():
        problems += lock_problems(lock.read_text(encoding="utf-8"))
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        problems += pyproject_problems(pyproject.read_text(encoding="utf-8"))
    for top in ("src", "scripts"):
        for path in sorted((root / top).rglob("*.py")):
            if path.resolve() == SELF:
                continue
            rel = path.relative_to(root)
            in_apply = rel.parts[: len(APPLY_DIR)] == APPLY_DIR
            problems += source_problems(
                rel.as_posix(), path.read_text(encoding="utf-8"), in_apply=in_apply
            )
    return problems


def main() -> int:
    problems = tree_problems(ROOT)
    for problem in problems:
        sys.stderr.write(f"error: {problem}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
