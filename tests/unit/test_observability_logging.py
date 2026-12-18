"""SPEC-004 FR-13: JSON or text logs, always bound with run_id, source and stage."""

from __future__ import annotations

import io
import json
import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.logging import (
    JsonFormatter,
    TextFormatter,
    bind_context,
    configure_logging,
    redact_text,
)

runner = CliRunner()


@pytest.fixture(autouse=True)
def _reset_logger() -> Iterator[None]:
    yield
    logging.getLogger("odyssean").handlers.clear()


def _log_with_context(fmt: str) -> list[str]:
    buffer = io.StringIO()
    configure_logging("INFO", stream=buffer, fmt=fmt)  # type: ignore[arg-type]
    with bind_context(run_id="run-1", source="greenhouse", stage="normalise"):
        logging.getLogger("odyssean.test").info("progress", extra={"postings": 5})
    return buffer.getvalue().splitlines()


def test_json_lines_carry_run_source_and_stage() -> None:
    """AC-14: every JSON line has the three bound fields and the record's extras."""
    [line] = _log_with_context("json")
    entry = json.loads(line)
    assert (entry["run_id"], entry["source"], entry["stage"]) == (
        "run-1",
        "greenhouse",
        "normalise",
    )
    assert entry["postings"] == 5


def test_text_lines_are_readable_and_carry_the_same_fields() -> None:
    [line] = _log_with_context("text")
    assert "INFO" in line
    assert "progress" in line
    assert "run_id=run-1" in line
    assert "source=greenhouse" in line
    assert "stage=normalise" in line
    assert "postings=5" in line
    assert not line.startswith("{")


def test_text_format_omits_unbound_fields_and_redacts() -> None:
    buffer = io.StringIO()
    configure_logging("INFO", stream=buffer, fmt="text")
    logging.getLogger("odyssean.test").info("mail me at jane@example.com")
    line = buffer.getvalue()
    assert "jane@example.com" not in line
    assert "run_id=" not in line


def test_text_format_shows_redacted_exceptions() -> None:
    buffer = io.StringIO()
    configure_logging("INFO", stream=buffer, fmt="text")
    try:
        raise ValueError("token=abc123def456")
    except ValueError:
        logging.getLogger("odyssean.test").exception("boom")
    assert "ValueError" in buffer.getvalue()
    assert "abc123def456" not in buffer.getvalue()


def test_formatter_classes_are_exposed() -> None:
    handler = configure_logging("INFO", stream=io.StringIO(), fmt="json").handlers[0]
    assert isinstance(handler.formatter, JsonFormatter)
    handler = configure_logging("INFO", stream=io.StringIO(), fmt="text").handlers[0]
    assert isinstance(handler.formatter, TextFormatter)


def test_default_handler_follows_the_current_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    """A handler made without a stream writes to whatever sys.stderr is when it logs."""
    configure_logging("INFO")
    logging.getLogger("odyssean.test").info("to stderr")
    assert "to stderr" in capsys.readouterr().err


def test_cli_configures_logging_from_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AC-15: the CLI sets logging up (it was never called before), honouring the format."""
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ODYSSEAN_LOG_FORMAT", "text")
    logging.getLogger("odyssean").handlers.clear()
    assert runner.invoke(app, ["config", "show"]).exit_code == 0
    handlers = logging.getLogger("odyssean").handlers
    assert len(handlers) == 1
    assert isinstance(handlers[0].formatter, TextFormatter)


def test_third_party_info_is_quiet_but_warnings_reach_the_stream() -> None:
    """Library INFO (one line per request) is dropped; their warnings are kept and redacted."""
    buffer = io.StringIO()
    configure_logging("INFO", stream=buffer)
    logging.getLogger("httpx").info("HTTP Request: GET https://x.test")
    logging.getLogger("ats_scrapers.scrapers.ashby").info("chatty")
    logging.getLogger("ats_scrapers.scrapers.ashby").warning("HEAD is not supported")
    lines = [json.loads(line) for line in buffer.getvalue().splitlines()]
    assert [entry["message"] for entry in lines] == ["HEAD is not supported"]


def _fake_aq_key() -> str:
    """Google's newer key format, built at runtime so no key-shaped literal lands in git."""
    return "AQ." + "x" * 20 + "-_" + "Y" * 28


def test_aq_key_is_redacted_in_a_log_record() -> None:
    key = _fake_aq_key()
    buffer = io.StringIO()
    configure_logging("INFO", stream=buffer, fmt="json")
    logging.getLogger("odyssean.test").info("request failed with key %s", key)
    assert key not in buffer.getvalue()
    assert "AQ." not in buffer.getvalue()


def test_aq_key_is_redacted_in_an_exception_message() -> None:
    key = _fake_aq_key()
    buffer = io.StringIO()
    configure_logging("INFO", stream=buffer, fmt="text")
    try:
        raise ValueError(f"API key not valid: {key}")
    except ValueError:
        logging.getLogger("odyssean.test").exception("boom")
    assert "ValueError" in buffer.getvalue()
    assert key not in buffer.getvalue()
    assert "x" * 20 not in buffer.getvalue()


def test_aq_key_is_redacted_inside_a_url_and_after_punctuation() -> None:
    key = _fake_aq_key()
    out = redact_text(f"GET https://host/v1?x={key}&y=1 and ({key}).")
    assert key not in out
    assert "x" * 20 not in out


@pytest.mark.parametrize(
    "text",
    ["See AQ.1 and AQ.short for details", "Q&A: AQ. is a prefix", "FAQ.abcdefghijklmnopqrstuvwxyz"],
)
def test_ordinary_text_with_aq_prefix_is_not_redacted(text: str) -> None:
    assert redact_text(text) == text
