"""A06 (FR-7; AC-7): stock Playwright build, no UA, proxy, fingerprint or init script."""

import dataclasses

import pytest

from atalanta.apply.allowlist import Allowlist
from atalanta.apply.hosts import FLOOR_HOSTS
from atalanta.apply.launch import (
    ALLOWED_ARGS,
    ALLOWED_KWARGS,
    LaunchRefused,
    build_launch_spec,
    check_launch_args,
)

SPEC = build_launch_spec("https://jobs.lever.co/acme/1", Allowlist(FLOOR_HOSTS))

BAD_ARGS = [
    "--user-agent=Mozilla/5.0",
    "--proxy-server=socks5://127.0.0.1:9050",
    "--proxy-pac-url=http://x/pac",
    "--disable-blink-features=AutomationControlled",
    "--enable-automation=false",
    "--headless",
    "--headless=new",
    "--remote-debugging-port=9222",
    "--remote-debugging-pipe",
    "--load-extension=/tmp/ext",
    "--disable-extensions-except=/tmp/ext",
    "--disable-web-security",
    "--ignore-certificate-errors",
    "--host-resolver-rules=MAP * evil.example",
    "--user-data-dir=/home/me/.config/chrome",
    "--lang=en-GB",
    "--window-size=1920,1080",
    "--no-sandbox",
    "--disable-features=IsolateOrigins",
    "--user-agent",
    "",
]


@pytest.mark.parametrize("arg", BAD_ARGS)
def test_no_ua_proxy_or_init_script(arg: str) -> None:
    """FR-7: only a fixed positive list of launch arguments is ever accepted."""
    with pytest.raises(LaunchRefused):
        check_launch_args([arg])
    with pytest.raises(LaunchRefused):
        check_launch_args([*ALLOWED_ARGS, arg])


def test_default_args_are_within_the_allowlist() -> None:
    assert set(SPEC.args) <= ALLOWED_ARGS
    check_launch_args(SPEC.args)


def test_kwargs_are_a_fixed_safe_set() -> None:
    kwargs = SPEC.playwright_kwargs()
    assert set(kwargs) <= ALLOWED_KWARGS
    assert kwargs["accept_downloads"] is False


@pytest.mark.parametrize(
    "key",
    [
        "user_agent",
        "proxy",
        "extra_http_headers",
        "executable_path",
        "channel",
        "ignore_default_args",
        "locale",
        "timezone_id",
        "geolocation",
        "permissions",
        "bypass_csp",
        "http_credentials",
        "storage_state",
        "service_workers",
        "env",
        "device_scale_factor",
    ],
)
def test_kwargs_never_carry_identity_or_circumvention_keys(key: str) -> None:
    assert key not in SPEC.playwright_kwargs()
    assert key not in ALLOWED_KWARGS


def test_spec_has_no_hook_for_init_scripts_or_overrides() -> None:
    """FR-7: the spec is frozen and has no field through which such options could be added."""
    names = {f.name for f in dataclasses.fields(SPEC)}
    assert names == {"start_url", "headless", "args"}
    with pytest.raises(dataclasses.FrozenInstanceError):
        SPEC.headless = True  # type: ignore[misc]
