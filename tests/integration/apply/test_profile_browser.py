"""A07 (FR-9, FR-3, FR-7): stock Chromium accepts and keeps the seeded permission blocks.

Browser-dependent: needs `uv run --all-extras playwright install chromium`. It only ever loads a
page served from 127.0.0.1 and runs headless, which the launch policy allows for the localhost
harness only. Headless runs auto-deny prompts whatever the profile says, so this checks that
Chromium loads and retains the seed; the headed behaviour needs the manual check in the notes.
"""

import json
import threading
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from atalanta.apply.allowlist import Allowlist
from atalanta.apply.launch import build_launch_spec
from atalanta.apply.profile_dir import ProfileFactory, blocked_content_settings

playwright_api = pytest.importorskip("playwright.sync_api")

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

PAGE = "<!doctype html><title>mock form</title><input id=a name=a>"


@pytest.fixture
def localhost_url(tmp_path: Path) -> Iterator[str]:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(PAGE, encoding="utf-8")
    handler = partial(SimpleHTTPRequestHandler, directory=str(site))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/index.html"
    finally:
        server.shutdown()
        server.server_close()


def test_chromium_keeps_seeded_permission_blocks(tmp_path: Path, localhost_url: str) -> None:
    allowlist = Allowlist([], localhost_harness=True)
    spec = build_launch_spec(localhost_url, allowlist, harness_headless=True)
    profile = ProfileFactory(tmp_path / "profiles").create("localhost")
    try:
        with playwright_api.sync_playwright() as p:
            try:
                context = p.chromium.launch_persistent_context(
                    str(profile.path), **spec.playwright_kwargs()
                )
            except playwright_api.Error as exc:
                if "Executable doesn't exist" in str(exc):
                    pytest.skip("Chromium not installed: run `playwright install chromium`")
                raise
            try:
                context.new_page().goto(localhost_url)
            finally:
                context.close()
        prefs = json.loads((profile.path / "Default" / "Preferences").read_text(encoding="utf-8"))
    finally:
        profile.cleanup()
    # Chromium rewrites Preferences on exit, so surviving values were loaded and accepted.
    settings = prefs["profile"]["default_content_setting_values"]
    for key, value in blocked_content_settings().items():
        assert settings[key] == value, key
    assert not profile.path.exists()
