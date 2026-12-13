"""FR-1 (AC-1), T-28, C18: active content in a CV file is refused before any parser sees it.

PDF JavaScript, launch actions and embedded files, DOCX macros, OLE objects, ActiveX and remote
templates are found by looking at structure only (bytes, zip entry names, relationship files);
nothing is executed or extracted.
"""

import io
import zipfile
import zlib
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.config.settings import Settings
from odyssean.cv import active_content
from odyssean.cv.active_content import ActiveContentKind, screen_active_content
from odyssean.cv.ingest import validate_cv
from odyssean.domain.errors import CVActiveContent

EVAL_CVS = Path(__file__).resolve().parents[3] / "docs" / "evals" / "cv_parse" / "cvs"
JS_PDF = b"%PDF-1.7\n1 0 obj\n<< /OpenAction << /S /JavaScript /JS (app.alert(1)) >> >>\nendobj\n"


def kinds(data: bytes, extension: str) -> set[ActiveContentKind]:
    return {finding.kind for finding in screen_active_content(data, extension)}


def make_zip(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w:document/>")
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_js_pdf_and_macro_docx_flagged() -> None:
    """AC-1: a PDF with JavaScript and a DOCX with a macro are each flagged by kind."""
    assert kinds(JS_PDF, ".pdf") == {ActiveContentKind.PDF_JAVASCRIPT}
    macro = make_zip({"word/vbaProject.bin": "x"})
    assert kinds(macro, ".docx") == {ActiveContentKind.DOCX_MACRO}


def test_clean_files_have_no_findings() -> None:
    assert screen_active_content(b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n", ".pdf") == ()
    assert screen_active_content(make_zip({}), ".docx") == ()


def test_pdf_name_obfuscation_is_normalised() -> None:
    """A hex-escaped key (/J#61vaScript) is the same name to a PDF reader."""
    data = b"%PDF-1.7\n1 0 obj\n<< /S /J#61vaScr#69pt >>\nendobj\n"
    assert kinds(data, ".pdf") == {ActiveContentKind.PDF_JAVASCRIPT}


def test_pdf_keys_inside_compressed_streams_are_found() -> None:
    """Object streams hide dictionaries from a byte scan; flate streams are inflated (bounded)."""
    body = zlib.compress(b"<< /S /Launch /F (cmd.exe) >>")
    data = (
        b"%PDF-1.7\n1 0 obj\n<< /Filter /FlateDecode >>\nstream\n" + body + b"\nendstream\nendobj\n"
    )
    assert kinds(data, ".pdf") == {ActiveContentKind.PDF_LAUNCH}


def test_pdf_embedded_file_and_launch_flagged() -> None:
    data = b"%PDF-1.7\n<< /Type /EmbeddedFile >> << /S /Launch >>\n"
    assert kinds(data, ".pdf") == {
        ActiveContentKind.PDF_EMBEDDED_FILE,
        ActiveContentKind.PDF_LAUNCH,
    }


def test_a_key_that_only_starts_like_js_is_not_flagged() -> None:
    assert screen_active_content(b"%PDF-1.7\n<< /JSON 1 /Javascripting 2 >>\n", ".pdf") == ()


def test_docx_ole_activex_and_remote_template_flagged() -> None:
    assert kinds(make_zip({"word/embeddings/oleObject1.bin": "x"}), ".docx") == {
        ActiveContentKind.DOCX_OLE
    }
    assert kinds(make_zip({"word/activeX/activeX1.xml": "x"}), ".docx") == {
        ActiveContentKind.DOCX_ACTIVEX
    }
    rels = (
        '<Relationships><Relationship Id="r1" TargetMode="External" '
        'Target="http://example.com/t.dotm" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/attachedTemplate"/></Relationships>'
    )
    assert kinds(make_zip({"word/_rels/settings.xml.rels": rels}), ".docx") == {
        ActiveContentKind.DOCX_REMOTE_TEMPLATE
    }


def test_macro_enabled_content_type_is_flagged_even_without_vba_part() -> None:
    types = '<Types><Override ContentType="application/vnd.ms-word.macroEnabled.main+xml"/></Types>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", types)
        archive.writestr("word/document.xml", "<w:document/>")
    assert kinds(buffer.getvalue(), ".docx") == {ActiveContentKind.DOCX_MACRO}


def test_docx_expansion_limit_flags_an_archive_bomb(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(active_content, "MAX_DOCX_UNCOMPRESSED_BYTES", 1000)
    data = make_zip({"word/media/big.bin": "0" * 5000})
    assert kinds(data, ".docx") == {ActiveContentKind.ARCHIVE_BOMB}


def test_validate_cv_refuses_before_parsing() -> None:
    """A malformed PDF with JavaScript is refused as active content, not as bad magic: the
    screen runs before the page-count parser touches the file."""
    limits = Settings(_env_file=None).cv
    with pytest.raises(CVActiveContent) as info:
        validate_cv(JS_PDF, "cv.pdf", limits)
    assert "JavaScript" in str(info.value)
    with pytest.raises(CVActiveContent):
        validate_cv(make_zip({"word/vbaProject.bin": "x"}), "cv.docx", limits)


def test_synthetic_eval_cvs_have_no_false_positives() -> None:
    files = sorted(p for p in EVAL_CVS.rglob("*") if p.suffix in {".pdf", ".docx"})
    assert files
    for path in files:
        assert screen_active_content(path.read_bytes(), path.suffix) == (), path.name


@given(st.binary(max_size=2000))
def test_arbitrary_bytes_never_raise(blob: bytes) -> None:
    screen_active_content(b"%PDF-" + blob, ".pdf")
    screen_active_content(b"PK\x03\x04" + blob, ".docx")
