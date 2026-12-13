"""FR-32, AC-32 (A66): no CI workflow names a real ATS or job-board host.

Real-site checks are a maintainer-only manual task (docs/runbooks/apply-real-site.md); the A17
guard blocks tests from reaching such hosts, and this keeps the workflows clean too.
"""

from pathlib import Path

from mock_ats.guard import REAL_ATS_SUFFIXES

ROOT = Path(__file__).resolve().parents[3]


def test_no_workflow_references_a_real_ats() -> None:
    hits = [
        f"{wf.name}: {suffix}"
        for wf in sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
        for suffix in REAL_ATS_SUFFIXES
        if suffix in wf.read_text(encoding="utf-8").lower()
    ]
    assert not hits, f"workflows mention real ATS hosts: {hits}"


def test_runbook_and_checklist_template_exist() -> None:
    assert (ROOT / "docs" / "runbooks" / "apply-real-site.md").is_file()
    template = ROOT / ".github" / "PULL_REQUEST_TEMPLATE" / "apply-real-site-check.md"
    assert "I pressed Submit myself" in template.read_text(encoding="utf-8")
