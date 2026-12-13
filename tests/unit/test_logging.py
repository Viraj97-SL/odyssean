"""NFR-4, NFR-2, T-15: structured JSON logs with run context, no PII or secrets."""

import io
import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest

from odyssean.config.logging import (
    REDACTED_EMAIL,
    REDACTED_PHONE,
    REDACTED_SECRET,
    bind_context,
    configure_logging,
    redact_text,
)


@pytest.fixture
def stream() -> Iterator[io.StringIO]:
    buffer = io.StringIO()
    configure_logging("DEBUG", stream=buffer)
    yield buffer
    logging.getLogger("odyssean").handlers.clear()


def _lines(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def test_lines_are_json_with_core_fields(stream: io.StringIO) -> None:
    logging.getLogger("odyssean.test").info("hello %s", "world")
    [entry] = _lines(stream)
    assert entry["message"] == "hello world"
    assert entry["level"] == "INFO"
    assert entry["logger"] == "odyssean.test"
    assert "ts" in entry


def test_run_id_and_source_on_every_line(stream: io.StringIO) -> None:
    """NFR-4: run_id and source appear on every line inside a bound context."""
    log = logging.getLogger("odyssean.test")
    with bind_context(run_id="run-1", source="greenhouse"):
        log.info("one")
        log.warning("two")
    log.info("outside")
    one, two, outside = _lines(stream)
    assert (one["run_id"], one["source"]) == ("run-1", "greenhouse")
    assert (two["run_id"], two["source"]) == ("run-1", "greenhouse")
    assert outside["run_id"] is None
    assert outside["source"] is None


def test_nested_context_restores_outer_values(stream: io.StringIO) -> None:
    log = logging.getLogger("odyssean.test")
    with bind_context(run_id="r", source="a"):
        with bind_context(source="b"):
            log.info("inner")
        log.info("outer")
    inner, outer = _lines(stream)
    assert (inner["run_id"], inner["source"]) == ("r", "b")
    assert (outer["run_id"], outer["source"]) == ("r", "a")


@pytest.mark.threat("T-15")
def test_no_pii_or_secrets_in_logs(stream: io.StringIO) -> None:
    """T-15, NFR-2/NFR-4: emails, phones and secrets never reach the log output."""
    log = logging.getLogger("odyssean.test")
    log.info("contact jane.doe@example.com or +44 7911 123456 or 020 7946 0958")
    log.info(
        "config api_key=sk-abcdefghijklmnopqrstuvwx token: abc123 Authorization: Bearer xyz.abc-123"
    )
    log.info("db postgresql://user:hunter2@host/db")
    log.info("extra fields", extra={"email": "a.b@example.org", "password": "hunter2"})
    try:
        raise ValueError("bad value for jane.doe@example.com")
    except ValueError:
        log.exception("failed")
    output = stream.getvalue()
    for leaked in (
        "jane.doe@example.com",
        "a.b@example.org",
        "7911 123456",
        "7946 0958",
        "sk-abcdefghijklmnopqrstuvwx",
        "abc123",
        "xyz.abc-123",
        "hunter2",
    ):
        assert leaked not in output, leaked


def test_redact_text_markers() -> None:
    assert redact_text("mail a@b.co") == f"mail {REDACTED_EMAIL}"
    assert REDACTED_PHONE in redact_text("call 07911 123456")
    assert REDACTED_SECRET in redact_text("password=hunter2")


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-12T10:00:00+00:00",
        "run 3f2b1c9e-1111-4222-8333-444455556666 took 1234567 ms",
        "fetched 20000 postings from 300 boards",
    ],
)
def test_redaction_leaves_ordinary_text_alone(text: str) -> None:
    assert redact_text(text) == text


def test_configure_logging_is_idempotent(stream: io.StringIO) -> None:
    configure_logging("INFO", stream=stream)
    logging.getLogger("odyssean.test").info("once")
    assert len(_lines(stream)) == 1


def test_invalid_level_rejected() -> None:
    with pytest.raises(ValueError, match="level"):
        configure_logging("LOUD")


def test_uk_national_insurance_numbers_are_redacted() -> None:
    """NFR-4, C68: an NI number in a logged CV line is masked, spaced or not."""
    from odyssean.config.logging import REDACTED_NI

    assert redact_text("NI QQ 12 34 56 A on file") == f"NI {REDACTED_NI} on file"
    assert redact_text("ni qq123456a") == f"ni {REDACTED_NI}"
    assert redact_text("QQQ 12 34 56 A") == "QQQ 12 34 56 A"  # not an NI shape
