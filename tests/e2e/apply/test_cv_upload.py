"""FR-13, AC-13 (A41): the CV goes in byte for byte, the form shows its filename.

Headless Chromium against the localhost mock ATS only. The page hashes the attached file itself
(Web Crypto, localhost is a secure context), so the check does not trust the tool's own copy.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from apply_harness import ats_page, ats_server  # noqa: F401 - fixtures `page` and `server`

from mock_ats import MockAtsServer
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.botwall import BotWallMonitor
from odyssean.apply.fill.engine import FillEngine
from odyssean.apply.fill.upload import (
    UploadFiller,
    UploadItem,
    accepts,
    register_file_names_script,
    sha256_of,
)
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.guard import ActionGuard
from odyssean.apply.schema.dom_snapshot import DomSnapshot, register_snapshot_script, take_snapshot
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APP = "app-1"
RESUME = "job_application[resume]"
COVER = "job_application[cover_letter_file]"
PAGE_HASH = """async (name) => {
  const file = document.getElementsByName(name)[0].files[0];
  const bytes = await file.arrayBuffer();
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, '0')).join('');
}"""


class Stack:
    def __init__(self, page: Any, flow: HandWrittenFlow, audit: AuditLog, staging: Path) -> None:
        self.page = page
        self.audit = audit
        self.guard = ActionGuard(Allowlist([], localhost_harness=True))
        register_snapshot_script(self.guard)
        register_file_names_script(self.guard)
        engine = FillEngine(
            page, self.guard, BotWallMonitor([]), flow=flow, audit=audit, application_id=APP
        )
        self.uploads = UploadFiller(engine, staging)

    def snapshot(self) -> DomSnapshot:
        return take_snapshot(self.page, self.guard)


@pytest.fixture
def stack(page: Any, tmp_path: Path) -> Iterator[Stack]:
    engine = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
    audit = AuditLog(engine, clock=lambda: NOW)
    flow = HandWrittenFlow(engine, audit, clock=lambda: NOW)
    flow.start(NewApplication(APP, "job-1", "Northwind", "direct", "greenhouse"))
    flow.request_approval(APP)
    flow.approve(APP, "a" * 64)
    flow.open_browser(APP)
    flow.begin_fill(APP)
    yield Stack(page, flow, audit, tmp_path / "staging")
    engine.dispose()


@pytest.fixture
def cv_file(tmp_path: Path) -> Path:
    path = tmp_path / "store" / "abc123.pdf"  # the store names files by hash, not by owner
    path.parent.mkdir()
    path.write_bytes(b"%PDF-1.4\n" + bytes(range(256)) * 40 + b"\n%%EOF")
    return path


def test_hash_equal_and_filename_shown(stack: Stack, server: MockAtsServer, cv_file: Path) -> None:
    """AC-13: the attached bytes hash equal to the store file; the form holds the filename."""
    stack.page.goto(server.url_for("greenhouse", "gh02"))
    letter = cv_file.parent / "my letter.txt"
    letter.write_text("A letter the user wrote.")
    outcomes = stack.uploads.fill_files(
        [
            UploadItem("cv", RESUME, "cv", cv_file, sha256_of(cv_file)),
            UploadItem("cl", COVER, "cover_letter", letter),
        ],
        stack.snapshot(),
    )
    assert [(o.field_id, o.status) for o in outcomes] == [("cv", "filled"), ("cl", "filled")]
    assert stack.page.evaluate(PAGE_HASH, RESUME) == sha256_of(cv_file)
    assert stack.page.evaluate(PAGE_HASH, COVER) == sha256_of(letter)
    names = stack.page.eval_on_selector_all(
        "input[type=file]", "els => els.map(e => e.files[0].name)"
    )
    assert names == ["CV.pdf", "my letter.txt"]  # neutral CV name; the user's own letter name
    assert server.posts() == []


def test_cover_letter_without_user_file_stays_blank(
    stack: Stack, server: MockAtsServer, cv_file: Path
) -> None:
    """AC-13: nothing is generated for a cover-letter field."""
    stack.page.goto(server.url_for("greenhouse", "gh02"))
    outcomes = stack.uploads.fill_files(
        [UploadItem("cl", COVER, "cover_letter", None)], stack.snapshot()
    )
    assert [(o.status, o.reason) for o in outcomes] == [("skipped", "no_user_file")]
    assert stack.page.eval_on_selector(f'[name="{COVER}"]', "e => e.files.length") == 0


def test_changed_store_file_or_wrong_type_is_not_uploaded(
    stack: Stack, server: MockAtsServer, cv_file: Path
) -> None:
    stack.page.goto(server.url_for("greenhouse", "gh01"))
    stack.page.set_content(
        '<form><input type="file" name="only_images" accept="image/*">'
        '<input type="file" name="docs" accept=".doc,.docx,application/pdf"></form>'
    )
    snap = stack.snapshot()
    results = stack.uploads.fill_files(
        [
            UploadItem("img", "only_images", "cv", cv_file),
            UploadItem("tampered", "docs", "cv", cv_file, "0" * 64),
            UploadItem("pdf", "docs", "cv", cv_file, sha256_of(cv_file)),
        ],
        snap,
    )
    assert [(o.field_id, o.status, o.reason) for o in results] == [
        ("img", "skipped", "type_not_accepted"),
        ("tampered", "skipped", "cv_store_file_changed"),
        ("pdf", "filled", None),
    ]


def test_oversize_missing_and_existing_files(
    stack: Stack, server: MockAtsServer, cv_file: Path, tmp_path: Path
) -> None:
    stack.page.goto(server.url_for("greenhouse", "gh01"))
    snap = stack.snapshot()
    small = UploadFiller(_engine(stack), tmp_path / "s2", max_bytes=10)
    assert [
        o.reason for o in small.fill_files([UploadItem("cv", RESUME, "cv", cv_file)], snap)
    ] == ["file_too_large"]
    gone = tmp_path / "gone.pdf"
    out = stack.uploads.fill_files([UploadItem("cv", RESUME, "cv", gone)], snap)
    assert out[0].reason == "file_missing"
    # a file the user chose by hand is kept
    stack.page.set_input_files(f'[name="{RESUME}"]', str(cv_file))
    again = stack.uploads.fill_files([UploadItem("cv", RESUME, "cv", cv_file)], snap)
    assert (again[0].status, again[0].reason) == ("kept_user_value", "file_already_chosen")


@pytest.mark.parametrize(
    ("accept", "name", "expected"),
    [
        ("", "a.pdf", True),
        (".pdf,.doc", "A.PDF", True),
        ("application/pdf", "a.pdf", True),
        ("image/*", "a.png", True),
        ("image/*", "a.pdf", False),
        (".doc,.docx", "a.pdf", False),
    ],
)
def test_accept_matching(accept: str, name: str, expected: bool) -> None:
    assert accepts(accept, Path(name)) is expected


def _engine(stack: Stack) -> FillEngine:
    return FillEngine(stack.page, stack.guard, BotWallMonitor([]))
