"""Key check: list the provider's models, confirm the configured one is there (FR-9, NFR-3).

No generation call is made. Failure reasons are typed and the messages are fixed strings, so
neither the key nor any provider response body can reach output or logs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Any, Final

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from odyssean.config.settings import LLMSettings

DEFAULT_TIMEOUT_SECONDS: Final = 10.0
AUTH_STATUS_CODES: Final = frozenset({400, 401, 403})  # Gemini answers 400 API_KEY_INVALID
MODEL_PREFIX: Final = "models/"
_MS_PER_SECOND: Final = 1000


class KeyCheckReason(StrEnum):
    OK = "ok"
    UNCONFIGURED = "unconfigured"
    KEY_REJECTED = "key_rejected"
    MODEL_MISSING = "model_missing"
    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"


_MESSAGES: Final = {
    KeyCheckReason.OK: "the key works and the configured model is listed",
    KeyCheckReason.UNCONFIGURED: (
        "set ODYSSEAN_LLM_PROVIDER, ODYSSEAN_LLM_API_KEY and ODYSSEAN_LLM_MODEL "
        "(and install the llm-gemini extra for gemini)"
    ),
    KeyCheckReason.KEY_REJECTED: "the provider refused the key; check it or create a new one",
    KeyCheckReason.MODEL_MISSING: "the key works but the configured model is not in its list",
    KeyCheckReason.TIMEOUT: "the provider did not answer in time",
    KeyCheckReason.UNREACHABLE: "the provider could not be reached or answered unexpectedly",
}


class KeyRejectedError(Exception):
    """The provider refused the credentials."""


class UnreachableError(Exception):
    """Network failure, server error or an unusable response."""


class CheckTimeoutError(Exception):
    """The provider did not answer within the timeout."""


class KeyCheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    reason: KeyCheckReason
    provider: str
    model: str | None
    model_count: int
    message: str


ModelLister = Callable[[LLMSettings, float], Awaitable[list[str]]]


def _result(reason: KeyCheckReason, settings: LLMSettings, model_count: int = 0) -> KeyCheckResult:
    return KeyCheckResult(
        ok=reason is KeyCheckReason.OK,
        reason=reason,
        provider=settings.provider,
        model=settings.model,
        model_count=model_count,
        message=_MESSAGES[reason],
    )


async def list_gemini_models(
    settings: LLMSettings, timeout_seconds: float, *, sdk_client: Any = None
) -> list[str]:
    """List models through the optional `google-genai` SDK (imported lazily)."""
    try:
        from google.genai import errors
    except ImportError as exc:
        raise UnreachableError("the llm-gemini extra is not installed") from exc
    client = sdk_client if sdk_client is not None else _gemini_client(settings, timeout_seconds)
    try:
        pager = await client.aio.models.list()
        return [str(model.name) async for model in pager]
    except errors.APIError as exc:
        if exc.code in AUTH_STATUS_CODES:
            raise KeyRejectedError("the provider refused the key") from None
        raise UnreachableError(f"the provider returned HTTP {exc.code}") from None
    except Exception as exc:  # noqa: BLE001  SDK/transport errors vary; map to a fixed message
        raise UnreachableError(f"{type(exc).__name__} while listing models") from None


def _gemini_client(settings: LLMSettings, timeout_seconds: float) -> Any:
    from google import genai
    from google.genai import types

    assert settings.api_key is not None  # noqa: S101  guarded by check_key
    return genai.Client(
        api_key=settings.api_key.get_secret_value(),
        http_options=types.HttpOptions(timeout=int(timeout_seconds * _MS_PER_SECOND)),
    )


class _ModelEntry(BaseModel):
    id: str


class _ModelList(BaseModel):
    data: list[_ModelEntry]


async def list_openai_models(
    settings: LLMSettings,
    timeout_seconds: float,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    """`GET {base_url}/models` on an OpenAI-compatible server."""
    from odyssean.llm.adapters.openai import DEFAULT_BASE_URL

    assert settings.api_key is not None  # noqa: S101  guarded by check_key
    url = f"{(settings.base_url or DEFAULT_BASE_URL).rstrip('/')}/models"
    headers = {"Authorization": f"Bearer {settings.api_key.get_secret_value()}"}
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout_seconds) as http:
            response = await http.get(url, headers=headers)
    except httpx.TimeoutException:
        raise CheckTimeoutError("the provider did not answer in time") from None
    except httpx.TransportError as exc:
        raise UnreachableError(f"{type(exc).__name__} calling the provider") from None
    if response.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
        raise KeyRejectedError("the provider refused the key")
    if response.status_code >= httpx.codes.BAD_REQUEST:
        raise UnreachableError(f"the provider returned HTTP {response.status_code}")
    try:
        return [entry.id for entry in _ModelList.model_validate(response.json()).data]
    except (ValueError, ValidationError):
        raise UnreachableError("the provider returned an unexpected body") from None


async def list_models(settings: LLMSettings, timeout_seconds: float) -> list[str]:
    """Dispatch to the configured provider's listing call."""
    if settings.provider == "gemini":
        return await list_gemini_models(settings, timeout_seconds)
    return await list_openai_models(settings, timeout_seconds)


def _normalise(name: str) -> str:
    return name.removeprefix(MODEL_PREFIX)


async def check_key(
    settings: LLMSettings,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    lister: ModelLister | None = None,
) -> KeyCheckResult:
    """Run the check; never raises for provider problems, never makes a generation call."""
    if settings.provider == "none" or settings.api_key is None or not settings.model:
        return _result(KeyCheckReason.UNCONFIGURED, settings)
    list_fn = lister or list_models
    try:
        names = await asyncio.wait_for(list_fn(settings, timeout_seconds), timeout_seconds)
    except (TimeoutError, CheckTimeoutError):
        return _result(KeyCheckReason.TIMEOUT, settings)
    except KeyRejectedError:
        return _result(KeyCheckReason.KEY_REJECTED, settings)
    except UnreachableError:
        return _result(KeyCheckReason.UNREACHABLE, settings)
    listed = {_normalise(name) for name in names}
    reason = (
        KeyCheckReason.OK
        if _normalise(settings.model) in listed
        else (KeyCheckReason.MODEL_MISSING)
    )
    return _result(reason, settings, len(listed))
