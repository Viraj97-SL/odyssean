"""FR-9, AC-9, NFR-3, T-59: `odyssean llm check` lists models, no generation, no key leak."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from google.genai import errors
from pydantic import SecretStr
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.settings import LLMSettings
from odyssean.llm import check
from odyssean.llm.check import KeyCheckReason, check_key

KEY = "AIzaSyCANARY-key-0123456789abcdef"
MODEL = "gemini-test-model"
runner = CliRunner()


def _settings(
    provider: str = "gemini", *, key: str | None = KEY, model: str | None = MODEL
) -> LLMSettings:
    return LLMSettings(
        provider=provider,
        api_key=SecretStr(key) if key else None,
        model=model,
        base_url="https://llm.example.com/v1",
    )


def _lister(
    names: list[str] | None = None, *, raises: Exception | None = None, delay: float = 0
) -> Callable[[LLMSettings, float], Awaitable[list[str]]]:
    async def lister(settings: LLMSettings, timeout_seconds: float) -> list[str]:
        if delay:
            await asyncio.sleep(delay)
        if raises is not None:
            raise raises
        return names or []

    return lister


async def test_typed_reasons_timeout_no_key_in_output() -> None:
    """FR-9: every failure has a typed reason and none contains the key."""
    cases = [
        (_settings(key=None), _lister([MODEL]), KeyCheckReason.UNCONFIGURED),
        (_settings(), _lister(raises=check.KeyRejectedError()), KeyCheckReason.KEY_REJECTED),
        (_settings(), _lister(["other-model"]), KeyCheckReason.MODEL_MISSING),
        (_settings(), _lister(raises=check.UnreachableError()), KeyCheckReason.UNREACHABLE),
        (_settings(), _lister([MODEL], delay=1.0), KeyCheckReason.TIMEOUT),
    ]
    for settings, lister, expected in cases:
        result = await check_key(settings, timeout_seconds=0.05, lister=lister)
        assert result.ok is False
        assert result.reason is expected
        assert KEY not in result.model_dump_json()
        assert KEY not in result.message


async def test_ok_when_configured_model_listed() -> None:
    result = await check_key(_settings(), lister=_lister(["gemini-x", MODEL]))
    assert result.ok is True
    assert result.reason is KeyCheckReason.OK
    assert result.model_count == 2


async def test_model_prefix_is_normalised() -> None:
    result = await check_key(_settings(), lister=_lister([f"models/{MODEL}"]))
    assert result.ok is True


async def test_unconfigured_when_provider_none_or_model_unset() -> None:
    for settings in (_settings("none"), _settings(model=None)):
        result = await check_key(settings, lister=_lister([MODEL]))
        assert result.reason is KeyCheckReason.UNCONFIGURED


class _FakePager:
    def __init__(self, names: list[str]) -> None:
        self._names = names

    def __aiter__(self) -> AsyncIterator[Any]:
        async def gen() -> AsyncIterator[Any]:
            for name in self._names:
                yield SimpleNamespace(name=name)

        return gen()


def _fake_sdk(names: list[str] | None = None, raises: Exception | None = None) -> Any:
    async def list_models() -> _FakePager:
        if raises is not None:
            raise raises
        return _FakePager(names or [])

    return SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(list=list_models)))


async def test_gemini_lists_models_via_sdk_without_generating() -> None:
    sdk = _fake_sdk([f"models/{MODEL}"])
    assert await check.list_gemini_models(_settings(), 5.0, sdk_client=sdk) == [f"models/{MODEL}"]


@pytest.mark.parametrize("code", [400, 401, 403])
async def test_gemini_auth_codes_mean_key_rejected(code: int) -> None:
    sdk = _fake_sdk(raises=errors.APIError(code, {"error": {"message": KEY}}))
    with pytest.raises(check.KeyRejectedError) as info:
        await check.list_gemini_models(_settings(), 5.0, sdk_client=sdk)
    assert KEY not in str(info.value)


async def test_gemini_other_errors_mean_unreachable() -> None:
    sdk = _fake_sdk(raises=errors.APIError(503, {"error": {"message": KEY}}))
    with pytest.raises(check.UnreachableError) as info:
        await check.list_gemini_models(_settings(), 5.0, sdk_client=sdk)
    assert KEY not in str(info.value)


def _openai_transport(
    status: int = 200, ids: list[str] | None = None, boom: bool = False
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if boom:
            raise httpx.ConnectError(f"cannot connect with {KEY}")
        return httpx.Response(status, json={"data": [{"id": i} for i in ids or []]})

    return httpx.MockTransport(handler), seen


async def test_openai_lists_via_models_endpoint() -> None:
    transport, seen = _openai_transport(ids=[MODEL, "b"])
    names = await check.list_openai_models(_settings("openai"), 5.0, transport=transport)
    assert names == [MODEL, "b"]
    assert [r.method for r in seen] == ["GET"]
    assert str(seen[0].url) == "https://llm.example.com/v1/models"


@pytest.mark.parametrize("status", [401, 403])
async def test_openai_auth_refused(status: int) -> None:
    transport, _ = _openai_transport(status=status)
    with pytest.raises(check.KeyRejectedError):
        await check.list_openai_models(_settings("openai"), 5.0, transport=transport)


async def test_openai_server_error_and_network_error_unreachable() -> None:
    for kwargs in ({"status": 500}, {"boom": True}):
        transport, _ = _openai_transport(**kwargs)
        with pytest.raises(check.UnreachableError) as info:
            await check.list_openai_models(_settings("openai"), 5.0, transport=transport)
        assert KEY not in str(info.value)


async def test_openai_timeout_is_typed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(check.CheckTimeoutError):
        await check.list_openai_models(
            _settings("openai"), 5.0, transport=httpx.MockTransport(handler)
        )


async def test_openai_malformed_body_unreachable() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"nope": 1}))
    with pytest.raises(check.UnreachableError):
        await check.list_openai_models(_settings("openai"), 5.0, transport=transport)


def _patch_lister(monkeypatch: pytest.MonkeyPatch, lister: Any) -> None:
    monkeypatch.setattr(check, "list_models", lister)
    monkeypatch.setenv("ODYSSEAN_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("ODYSSEAN_LLM_API_KEY", KEY)
    monkeypatch.setenv("ODYSSEAN_LLM_MODEL", MODEL)


def test_cli_exit_codes_and_no_key_in_output(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """FR-9: exit 0 when listed; non-zero with the typed reason otherwise; key never printed."""
    caplog.set_level(logging.DEBUG)
    _patch_lister(monkeypatch, _lister([MODEL]))
    ok = runner.invoke(app, ["llm", "check"])
    assert ok.exit_code == 0

    expectations = {
        "key_rejected": (_lister(raises=check.KeyRejectedError()), 1),
        "model_missing": (_lister(["x"]), 1),
        "unreachable": (_lister(raises=check.UnreachableError()), 1),
    }
    for reason, (lister, code) in expectations.items():
        _patch_lister(monkeypatch, lister)
        failed = runner.invoke(app, ["llm", "check"])
        assert failed.exit_code == code
        assert reason in failed.output
        assert KEY not in failed.output
    assert KEY not in caplog.text


def test_cli_unconfigured_is_usage_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_LLM_PROVIDER", "none")
    monkeypatch.delenv("ODYSSEAN_LLM_API_KEY", raising=False)
    result = runner.invoke(app, ["llm", "check"])
    assert result.exit_code == 2
    assert "unconfigured" in result.output
