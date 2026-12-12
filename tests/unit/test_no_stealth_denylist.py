"""A05 (FR-7; AC-7; T-47): stealth, solver, UA, proxy and init-script use fails CI."""

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _module() -> Any:
    path = ROOT / "scripts" / "check_no_stealth_denylist.py"
    spec = importlib.util.spec_from_file_location("check_no_stealth_denylist", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _lock(*names: str) -> str:
    return "".join(f'[[package]]\nname = "{n}"\nversion = "1.0"\n\n' for n in names)


BANNED_PACKAGES = [
    "playwright-stealth",
    "undetected_playwright",
    "Undetected-Chromedriver",
    "patchright",
    "rebrowser-playwright",
    "camoufox",
    "cloakbrowser",
    "httpcloak",
    "curl-cffi",
    "tls-client",
    "2captcha-python",
    "anticaptchaofficial",
    "capsolver",
    "fake-useragent",
    "browserforge",
    "selenium-stealth",
    "my-stealth-helper",
]


@pytest.mark.parametrize("name", BANNED_PACKAGES)
def test_lock_with_banned_package_fails(name: str) -> None:
    """FR-7: a denylisted package in uv.lock is reported."""
    assert _module().lock_problems(_lock("httpx", name))


def test_lock_clean_passes() -> None:
    assert _module().lock_problems(_lock("httpx", "playwright", "greenlet", "pyee")) == []


def test_pyproject_dependency_banned() -> None:
    text = '[project]\ndependencies = ["httpx", "playwright-stealth>=1"]\n'
    assert _module().pyproject_problems(text)
    assert _module().pyproject_problems('[project]\ndependencies = ["httpx"]\n') == []


# (snippet, in_apply_package) pairs that must each be reported.
VIOLATIONS = [
    ("import playwright_stealth", False),
    ("from undetected_chromedriver import Chrome", False),
    ("import twocaptcha", False),
    ("from curl_cffi import requests", False),
    ("URL = 'https://2captcha.com/in.php'", False),
    ("JS = \"Object.defineProperty(navigator, 'webdriver', {get: () => false})\"", False),
    ("JS = 'navigator.webdriver = undefined'", False),
    ("ARG = '--disable-blink-features=AutomationControlled'", False),
    ("browser.new_context(user_agent='Mozilla/5.0')", True),
    ("browser.new_context(proxy={'server': 'http://p'})", True),
    ("p.chromium.launch(proxy=None, executable_path='/x/chrome')", True),
    ("p.chromium.launch(ignore_default_args=['--enable-automation'])", True),
    ("context.add_init_script('x')", True),
    ("page.add_init_script(path='x.js')", True),
    ("ARGS = ['--user-agent=Foo']", True),
    ("ARGS = ['--proxy-server=socks5://x']", True),
    ("ctx.setUserAgent('x')", True),
    ("headers = {'User-Agent': 'Mozilla'}", True),
    ("x = ProxySettings(server='x')", True),
]


@pytest.mark.parametrize(("snippet", "in_apply"), VIOLATIONS)
def test_fails_on_injected_names_and_passes_clean_tree_snippets(
    snippet: str, in_apply: bool
) -> None:
    """FR-7: each injected construct is reported."""
    assert _module().source_problems("src/odyssean/x.py", snippet + "\n", in_apply=in_apply)


@pytest.mark.parametrize(
    "snippet",
    [
        '"""Docstring: we never set user_agent or add_init_script or navigator.webdriver."""',
        "# comment: proxy=None and add_init_script are banned\nx = 1",
        "from playwright.sync_api import sync_playwright",
        "client = httpx.Client(headers={'Accept': 'text/html'})",
    ],
)
def test_clean_snippets_pass(snippet: str) -> None:
    assert _module().source_problems("src/odyssean/apply/x.py", snippet + "\n", in_apply=True) == []


def test_apply_only_rules_do_not_flag_http_connectors() -> None:
    """The identifying User-Agent of the HTTP client is legitimate outside the apply package."""
    code = "client = httpx.Client(headers={'User-Agent': 'odyssean'}, proxy='')\n"
    assert _module().source_problems("src/odyssean/connectors/x.py", code, in_apply=False) == []


def test_syntax_error_is_reported_not_skipped() -> None:
    assert _module().source_problems("src/odyssean/x.py", "def (:\n", in_apply=False)


def test_fails_on_injected_names_and_passes_clean_tree(tmp_path: Path) -> None:
    """AC-7: the real tree is clean; an injected file makes the tree scan fail."""
    module = _module()
    assert module.tree_problems(ROOT) == []
    (tmp_path / "src" / "odyssean" / "apply").mkdir(parents=True)
    (tmp_path / "scripts").mkdir()
    bad = tmp_path / "src" / "odyssean" / "apply" / "evil.py"
    bad.write_text("ctx.add_init_script('x')\n", encoding="utf-8")
    problems = module.tree_problems(tmp_path)
    assert any("evil.py" in p for p in problems)
