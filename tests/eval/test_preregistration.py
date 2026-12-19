"""FR-20, FR-21: EXP documents are pre-registered and their decision rule cannot move."""

import json
import re
from pathlib import Path

import pytest

from odyssean.evals.prereg import (
    PreregistrationError,
    check_results_file,
    decision_rule_hash,
    extract_section,
    find_results_files,
)

ROOT = Path(__file__).resolve().parents[2]
EXP_019 = ROOT / "docs" / "experiments" / "EXP-019.md"
TEMPLATE_SECTIONS = [
    "Question",
    "Hypothesis",
    "Baseline",
    "Candidates",
    "Dataset",
    "Metrics and decision rule",
    "Method",
    "Results",
    "Analysis",
    "Decision",
    "Follow-ups",
]
ARMS = ["BM25", "SBERT", "JobBERT-v2", "hybrid RRF", "reranker", "LLM judge"]


HUMAN_RESULTS = ROOT / "docs" / "evals" / "human"


def _frozen(exp_id: str, set_name: str) -> Path | None:
    """The committed results file of `exp_id`, or None while the experiment has not run."""
    path = HUMAN_RESULTS / set_name / "results" / f"{exp_id}.json"
    return path if path.is_file() else None


def _check_status_and_outcome(text: str, exp_id: str, set_name: str) -> None:
    """Before a run: placeholders with no numbers. After: status Done and the file is cited."""
    frozen = _frozen(exp_id, set_name)
    if frozen is None:
        assert "| Status | Pre-registered (not run) |" in text
        for title in ("Results", "Analysis", "Decision"):
            body = extract_section(text, title)
            assert "not run" in body.lower()
            assert not re.search(r"\d", re.sub(r"[A-Z]+-\d+", "", body)), title
        return
    assert "| Status | Done (" in text, f"{exp_id} has frozen results: its status must say Done"
    assert f"results/{exp_id}.json" in extract_section(text, "Results"), "results file not cited"
    for title in ("Results", "Analysis", "Decision"):
        assert "not run." not in extract_section(text, title).lower()[:9], title


def test_exp019_sections_nonempty() -> None:
    """FR-20: EXP-019 states every pre-registration section, and no result, before any run."""
    text = EXP_019.read_text(encoding="utf-8")
    _check_status_and_outcome(text, "EXP-019", "relevance")
    for title in TEMPLATE_SECTIONS:
        assert extract_section(text, title), f"section {title!r} is empty"
    candidates = extract_section(text, "Candidates")
    for arm in ARMS:
        assert arm in candidates, f"arm {arm!r} missing from Candidates"
    rule = extract_section(text, "Metrics and decision rule")
    for needle in (
        "nDCG@10",
        "paired bootstrap",
        "excludes zero",
        "resamples",
        "seed",
        "p50",
        "p95",
        "per 1,000 queries",
        "minimum detectable difference",
        "best deterministic arm",
        "default unchanged",
        "negative results",
    ):
        assert needle.lower() in rule.lower(), f"decision rule lacks {needle!r}"
    assert "not yet labelled" in extract_section(text, "Dataset").lower()


def test_results_sections_hold_no_numbers_before_a_run() -> None:
    """FR-20: Results, Analysis and Decision are placeholders while the status says not run."""
    text = EXP_019.read_text(encoding="utf-8")
    if _frozen("EXP-019", "relevance") is not None:
        pytest.skip("EXP-019 has run; its outcome sections are checked against the frozen file")
    for title in ("Results", "Analysis", "Decision"):
        body = extract_section(text, title)
        assert "not run" in body.lower()
        assert not re.search(r"\d", re.sub(r"[A-Z]+-\d+", "", body)), title


def test_extract_section_rejects_unknown_title() -> None:
    """FR-20: asking for a section that is not there is an error, never an empty string."""
    with pytest.raises(PreregistrationError):
        extract_section("# T\n\n## Question\nx\n", "Nope")


_EXP = (
    "# EXP-099: T\n\n## Hypothesis\nh\n\n"
    "## Metrics and decision rule (fixed before running)\nBeat BM25 by a positive interval.\n\n"
    "## Results\nnone yet\n"
)


def _results(tmp_path: Path, rule_hash: str, name: str = "EXP-099.json") -> Path:
    path = tmp_path / "results" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        json.dumps(
            {"records": [{"manifest": {"experiment": "EXP-099", "decision_rule_hash": rule_hash}}]}
        ),
        encoding="utf-8",
    )
    return path


def test_rule_hash_unchanged_after_results(tmp_path: Path) -> None:
    """FR-20: editing the decision rule after results exist fails; other sections may change."""
    exp = tmp_path / "EXP-099.md"
    exp.write_text(_EXP, encoding="utf-8")
    results = _results(tmp_path, decision_rule_hash(_EXP))
    check_results_file(results, exp)  # untouched: passes
    exp.write_text(_EXP.replace("none yet", "table goes here"), encoding="utf-8")
    check_results_file(results, exp)  # Results section may be filled in
    exp.write_text(_EXP.replace("positive interval", "any positive delta"), encoding="utf-8")
    with pytest.raises(PreregistrationError, match="changed after results"):
        check_results_file(results, exp)
    exp.write_text(_EXP.replace("## Metrics and decision rule", "## Metrics"), encoding="utf-8")
    with pytest.raises(PreregistrationError):
        check_results_file(results, exp)  # removing the section is also a change


def test_results_without_a_rule_hash_are_refused(tmp_path: Path) -> None:
    """FR-20: a results file that does not carry the hash cannot be checked, so it fails."""
    exp = tmp_path / "EXP-099.md"
    exp.write_text(_EXP, encoding="utf-8")
    bare = tmp_path / "results" / "EXP-099.json"
    bare.parent.mkdir()
    bare.write_text(json.dumps({"records": [{"manifest": {}}]}), encoding="utf-8")
    with pytest.raises(PreregistrationError, match="decision_rule_hash"):
        check_results_file(bare, exp)


def test_every_committed_results_file_matches_its_exp_rule() -> None:
    """FR-20: each frozen results file under docs/evals/human matches its EXP document today."""
    for results in find_results_files(ROOT / "docs" / "evals" / "human"):
        exp = ROOT / "docs" / "experiments" / f"{results.stem}.md"
        assert exp.is_file(), f"{results} has no {exp.name}"
        check_results_file(results, exp)


EXP_022 = ROOT / "docs" / "experiments" / "EXP-022.md"
EXP_022_RESULTS = ROOT / "docs" / "evals" / "agents" / "results"


def test_exp022_sections_nonempty() -> None:
    """FR-32, FR-20: EXP-022 states arms, metrics, rule and branching trigger before any run."""
    text = EXP_022.read_text(encoding="utf-8")
    if any(EXP_022_RESULTS.glob("EXP-022-*.json")):
        assert "| Status | Done (" in text, "EXP-022 has frozen results: its status must say Done"
    else:
        assert "| Status | Pre-registered (not run) |" in text
    for title in TEMPLATE_SECTIONS_AGENTS:
        assert extract_section(text, title), f"section {title!r} is empty"
    rule = extract_section(text, "Metrics and decision rule")
    for needle in (
        "conformance",
        "pass^k",
        "code size",
        "import time",
        "install size",
        "cap enforcement",
        "branching trigger",
        "negative results",
        "LangGraph",
    ):
        assert needle.lower() in rule.lower(), f"decision rule lacks {needle!r}"
    candidates = extract_section(text, "Candidates")
    assert "hand-written" in candidates.lower()
    assert "Pydantic AI" in candidates


EXP_020 = ROOT / "docs" / "experiments" / "EXP-020.md"
EXP_021 = ROOT / "docs" / "experiments" / "EXP-021.md"


def test_exp020_sections_nonempty() -> None:
    """FR-17, FR-20: EXP-020 states arms, routing, metrics and the rule, and no result."""
    text = EXP_020.read_text(encoding="utf-8")
    _check_status_and_outcome(text, "EXP-020", "postings")
    for title in TEMPLATE_SECTIONS:
        assert extract_section(text, title), f"section {title!r} is empty"
    candidates = extract_section(text, "Candidates")
    for arm in ("rules", "llm", "hybrid"):
        assert arm in candidates, f"arm {arm!r} missing from Candidates"
    for needle in ("`other`", "`unknown`", "unparsed", "routed"):
        assert needle in candidates, f"routing rule lacks {needle!r}"
    rule = extract_section(text, "Metrics and decision rule")
    for needle in (
        "accuracy",
        "macro-F1",
        "routed share",
        "per 1,000 postings",
        "paired bootstrap",
        "excludes zero",
        "seed",
        "rules stay the default",
        "negative result",
    ):
        assert needle.lower() in rule.lower(), f"decision rule lacks {needle!r}"
    assert "not yet labelled" in extract_section(text, "Dataset").lower()


TEMPLATE_SECTIONS_AGENTS = [
    "Question",
    "Hypothesis",
    "Baseline",
    "Candidates",
    "Dataset",
    "Metrics and decision rule",
    "Method",
    "Results",
    "Analysis",
    "Decision",
    "Follow-ups",
]


def test_exp021_sections_nonempty() -> None:
    """FR-19, FR-20: EXP-021 states the grade collapse, metrics, kappa rule and faithfulness."""
    text = EXP_021.read_text(encoding="utf-8")
    _check_status_and_outcome(text, "EXP-021", "relevance")
    for title in TEMPLATE_SECTIONS:
        assert extract_section(text, title), f"section {title!r} is empty"
    rule = extract_section(text, "Metrics and decision rule")
    for needle in (
        "collapse",
        "Cohen's kappa",
        "PABAK",
        "linear weighted kappa",
        "quadratic weighted kappa",
        "confusion matrix",
        "bias",
        "bootstrap",
        "intra-rater",
        "0.6",
        "faithfulness",
        "negative result",
    ):
        assert needle.lower() in rule.lower(), f"decision rule lacks {needle!r}"
    assert "not yet labelled" in extract_section(text, "Dataset").lower()


EXP_023 = ROOT / "docs" / "experiments" / "EXP-023.md"
EXP_023_RESULTS = ROOT / "docs" / "evals" / "agents" / "results" / "EXP-023.json"


def test_exp023_sections_nonempty() -> None:
    """FR-49, FR-20: EXP-023 states scenarios, both rules and its stopping rule before any run."""
    text = EXP_023.read_text(encoding="utf-8")
    if EXP_023_RESULTS.is_file():
        assert "| Status | Done (" in text, "EXP-023 has frozen results: its status must say Done"
        check_results_file(EXP_023_RESULTS, EXP_023)
    else:
        assert "| Status | Pre-registered (not run) |" in text
        for title in ("Results", "Analysis", "Decision"):
            body = extract_section(text, title)
            assert "not run" in body.lower()
            assert not re.search(r"\d", re.sub(r"[A-Z]+-\d+", "", body)), title
    for title in TEMPLATE_SECTIONS_AGENTS:
        assert extract_section(text, title), f"section {title!r} is empty"
    candidates = extract_section(text, "Candidates")
    for arm in ("discovery-agent", "discovery-baseline", "analyst-agent", "analyst-baseline"):
        assert arm in candidates, f"arm {arm!r} missing from Candidates"
    rule = extract_section(text, "Metrics and decision rule")
    for needle in (
        "paired",
        "bootstrap",
        "lower bound is above zero",
        "pass^3",
        "seed 20261219",
        "minimum detectable difference",
        "inconclusive",
        "negative results",
        "default does not change",
        "stopping rule for spend",
        "$10",
    ):
        assert needle.lower() in rule.lower(), f"decision rule lacks {needle!r}"


EXP_024 = ROOT / "docs" / "experiments" / "EXP-024.md"


def test_exp024_sections_nonempty() -> None:
    """FR-17, FR-20: EXP-024 states its arm, prompt limits, rule and spend stop before any run."""
    text = EXP_024.read_text(encoding="utf-8")
    _check_status_and_outcome(text, "EXP-024", "postings")
    for title in TEMPLATE_SECTIONS:
        assert extract_section(text, title), f"section {title!r} is empty"
    candidates = extract_section(text, "Candidates")
    for arm in ("rules", "llm-short"):
        assert arm in candidates, f"arm {arm!r} missing from Candidates"
    rule = extract_section(text, "Metrics and decision rule").lower()
    for needle in ("paired bootstrap", "excludes zero", "usd 1.00", "seed", "negative result"):
        assert needle in rule, f"decision rule lacks {needle!r}"
