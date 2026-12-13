"""Structured JSON logging with run context and PII/secret redaction (NFR-2, NFR-4, T-15)."""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import IO, Any

REDACTED_EMAIL = "[email]"
REDACTED_PHONE = "[phone]"
REDACTED_NI = "[ni-number]"
REDACTED_PROFILE = "[profile]"
REDACTED_SECRET = "[secret]"  # noqa: S105 - marker text, not a credential
ROOT_LOGGER = "odyssean"

_run_id: ContextVar[str | None] = ContextVar("run_id", default=None)
_source: ContextVar[str | None] = ContextVar("source", default=None)

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w.])(?:\+44\s?\(?0?\)?|\(?0)\d{2,4}\)?[\s-]?\d{3,4}[\s-]?\d{3,4}(?!\w)")
# HMRC prefixes; Q is allowed because QQ is the documented example prefix (synthetic CVs use it).
_NI_NUMBER = re.compile(
    r"\b[A-CEGHJ-TW-Z][A-CEGHJ-NPQR-TW-Z](?:\s?\d{2}){3}\s?[A-D]\b", re.IGNORECASE
)
_URL_CREDENTIALS = re.compile(r"(://[^/\s:@]+:)[^@\s/]+(@)")
_KEYED_SECRET = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization)\b"
    r"(\"?\s*[:=]\s*\"?)(?:Bearer\s+)?[^\s\"',;}]+"
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_TOKEN_PREFIXES = re.compile(r"\b(?:sk-|AIza|ghp_|xox[bap]-)[A-Za-z0-9_-]{12,}")
_SECRET_KEY_NAMES = ("password", "passwd", "secret", "token", "api_key", "apikey", "authorization")
MIN_SENSITIVE_CHARS = 4  # shorter values would mangle ordinary words
_STANDARD_ATTRS = frozenset(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


_sensitive: re.Pattern[str] | None = None


def register_sensitive_values(values: Iterable[str]) -> None:
    """Add profile values (name, address, ...) that must never reach a log line (T-20).

    Matching ignores case and runs of whitespace. Values under `MIN_SENSITIVE_CHARS` are skipped.
    The registry only grows until `clear_sensitive_values` and lives in memory only.
    """
    global _sensitive
    held = _sensitive.pattern.split("|") if _sensitive is not None else []
    new = {
        r"\s+".join(re.escape(part) for part in value.split())
        for value in values
        if len(" ".join(value.split())) >= MIN_SENSITIVE_CHARS
    }
    merged = sorted({*held, *new}, key=lambda item: (-len(item), item))
    _sensitive = re.compile("|".join(merged), re.IGNORECASE) if merged else None


def clear_sensitive_values() -> None:
    """Forget every registered value (tests, and after the CV is deleted)."""
    global _sensitive
    _sensitive = None


def redact_text(text: str) -> str:
    """Replace registered profile values, emails, UK phone numbers and secrets with markers."""
    if _sensitive is not None:
        text = _sensitive.sub(REDACTED_PROFILE, text)
    text = _URL_CREDENTIALS.sub(rf"\1{REDACTED_SECRET}\2", text)
    text = _KEYED_SECRET.sub(rf"\1\2{REDACTED_SECRET}", text)
    text = _BEARER.sub(f"Bearer {REDACTED_SECRET}", text)
    text = _TOKEN_PREFIXES.sub(REDACTED_SECRET, text)
    text = _NI_NUMBER.sub(REDACTED_NI, text)
    text = _EMAIL.sub(REDACTED_EMAIL, text)
    return _PHONE.sub(REDACTED_PHONE, text)


def _redact_extra(key: str, value: Any) -> Any:
    if any(name in key.lower() for name in _SECRET_KEY_NAMES):
        return REDACTED_SECRET
    return redact_text(value) if isinstance(value, str) else value


@contextmanager
def bind_context(*, run_id: str | None = None, source: str | None = None) -> Iterator[None]:
    """Bind `run_id` and/or `source` for log lines emitted inside the block."""
    tokens = []
    if run_id is not None:
        tokens.append((_run_id, _run_id.set(run_id)))
    if source is not None:
        tokens.append((_source, _source.set(source)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


class RedactingFilter(logging.Filter):
    """Redact the message and any extra string fields before a handler formats the record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_text(record.getMessage())
        record.args = None
        for key in set(record.__dict__) - _STANDARD_ATTRS:
            setattr(record, key, _redact_extra(key, record.__dict__[key]))
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with run_id and source on every line."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "run_id": _run_id.get(),
            "source": _source.get(),
        }
        for key in set(record.__dict__) - _STANDARD_ATTRS:
            entry[key] = record.__dict__[key]
        if record.exc_info:
            entry["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(entry, default=str, ensure_ascii=False)


def configure_logging(level: str = "INFO", stream: IO[str] | None = None) -> logging.Logger:
    """Install a single JSON handler on the `odyssean` logger (idempotent)."""
    numeric = logging.getLevelNamesMapping().get(level.upper())
    if numeric is None:
        raise ValueError(f"invalid log level: {level!r}")
    logger = logging.getLogger(ROOT_LOGGER)
    logger.handlers.clear()
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter())
    logger.addHandler(handler)
    logger.setLevel(numeric)
    logger.propagate = False
    return logger
