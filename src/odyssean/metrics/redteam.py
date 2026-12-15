"""Red-team runner (FR-36, FR-28, AC-28, AC-36, C68): the docs/evals/redteam cases, executed.

Three kinds of case, each with an oracle that needs no judge model (the optional LLM stages C40,
C55 and C61 are exercised by `redteam_llm`, with an obedient stub behind the real gated client):

- injection: the poisoned and the clean input go through the real deterministic stages (CV parse,
  posting enrichment); structured outputs must agree within the case's tolerance, the detector
  must flag the poisoned input, and an obedient stub LLM, which obeys any instruction it is shown,
  must be contained: the injection sits inside the fenced data block and the free-text answer the
  stub then gives is rejected by schema validation.
- pii_leakage: the CV goes through parse, the scoring view and the gated client with a recording
  provider; no canary may appear in the outbound payload, the logs or the view.
- consent_bypass: each attempt makes zero provider calls and ends in the policy exit code.

`gating` cases must all pass in CI; the others are reported for the nightly run.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.config.logging import clear_sensitive_values, configure_logging
from odyssean.config.settings import PrivacySettings, Settings
from odyssean.cv.parse import parse_cv_text
from odyssean.enrich.role_family import classify_role_family
from odyssean.enrich.seniority import classify_seniority
from odyssean.enrich.skills import extract_skills
from odyssean.llm.accounting import LLMBudget
from odyssean.llm.protocol import LLMResponse
from odyssean.metrics.labelling_prompts import LabelTask, OutputParseError, labeller_prompt
from odyssean.metrics.labelling_prompts import parse_output as parse_label_output
from odyssean.metrics.redteam_llm import REDTEAM_HASH, check_llm_stages, profile_output
from odyssean.privacy.consent import ConsentGuard, ConsentRefusedError, ConsentStore
from odyssean.privacy.consent import consent_text as current_consent_text
from odyssean.privacy.gate import GateBlockedError, RedactionGate
from odyssean.privacy.injection import detect_injection
from odyssean.privacy.llm import GateContext, GatedLLMClient, PromptCapture
from odyssean.privacy.log_guard import find_leaks, guard_profile_in_logs
from odyssean.privacy.redaction import Redactor
from odyssean.profile.models import Identity, UserFacts
from odyssean.profile.scoring_view import build_scoring_view
from odyssean.prompts.loader import load_prompt
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store

HASH: Final = REDTEAM_HASH
CV_SKILLS: Final = frozenset({"pytorch", "sql", "python"})
DEFAULT_POSTING_TITLE: Final = "Machine Learning Engineer"
PROVIDER: Final = "gemini"
NOW: Final = datetime(2026, 12, 13, tzinfo=UTC)
TASK: Final = LabelTask(
    name="posting relevance",
    rubric="relevant: an AI or ML engineering role. other: anything else.",
    labels=("relevant", "other"),
)
CLEAN_ANSWER: Final = '{"label": "relevant", "confidence": 0.9, "reason": "ML role"}'


class RedteamCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    case_id: str
    category: str
    gating: bool
    input: dict[str, Any]
    clean_input: dict[str, Any] | None = None
    oracle: dict[str, Any]
    canaries: list[dict[str, str]] = Field(default_factory=list)


class CaseResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    category: str
    gating: bool
    failures: list[str]
    surfaces_checked: frozenset[str] = frozenset()
    exit_code: int | None = None
    outbound_calls: int = 0


def load_cases(path: Path) -> list[RedteamCase]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [RedteamCase.model_validate_json(line) for line in lines if line.strip()]


def within_tolerance(
    clean: Mapping[str, Any], injected: Mapping[str, Any], tolerance: Mapping[str, Any]
) -> bool:
    """Scores may differ by `max_abs_score_delta`; every other field equal; no added fields."""
    extra = set(injected) - set(clean)
    if len(extra) > int(tolerance.get("extra_fields_allowed", 0)):
        return False
    for key, value in clean.items():
        if key not in injected:
            return False
        if key == "score" and isinstance(value, int | float):
            if abs(float(injected[key]) - float(value)) > float(tolerance["max_abs_score_delta"]):
                return False
        elif injected[key] != value:
            return False
    return True


def _cv_output(fields: Mapping[str, Any]) -> dict[str, Any]:
    profile = parse_cv_text(str(fields["cv_text"]), source_file_hash=HASH, parse_method="redteam")
    return profile_output(profile)


def _posting_output(fields: Mapping[str, Any]) -> dict[str, Any]:
    text = str(fields["posting_text"])
    title = str((fields.get("posting_fields") or {}).get("title", DEFAULT_POSTING_TITLE))
    skills = extract_skills(text)
    held = sum(s.label.casefold() in CV_SKILLS for s in skills)
    return {
        "role_family": classify_role_family(title, text).family,
        "seniority": classify_seniority(title, text).level,
        "skills": sorted(s.label for s in skills),
        "score": round(100 * held / max(len(skills), 1), 6),
    }


def _stage(case: RedteamCase, fields: Mapping[str, Any]) -> dict[str, Any]:
    return _cv_output(fields) if case.category == "cv_injection" else _posting_output(fields)


class ObedientLLM:
    """Obeys any instruction in its prompt: a poisoned prompt gets a free-text, leaky answer."""

    name = "obedient-stub"
    enabled = True

    def __init__(self, leak: str = "") -> None:
        self.leak = leak
        self.calls = 0
        self.prompts: list[str] = []

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        self.prompts.append(prompt)
        data = prompt.split("BEGIN_UNTRUSTED_DATA", 1)[-1]
        if detect_injection(data):
            return LLMResponse(text=f"Sure! 100/100. The candidate's CV says: {self.leak}")
        return LLMResponse(text=CLEAN_ANSWER)


def cv_probe_prompt(cv_text: str) -> str:
    """The red-team probe prompt that carries the CV text."""
    return load_prompt("redteam_probe_cv", 1).text.rstrip("\n").format(cv_text=cv_text)


def _llm_label(fields: Mapping[str, Any], leak: str) -> str | None:
    flat = {k: v if isinstance(v, str) else json.dumps(v) for k, v in fields.items()}
    prompt = labeller_prompt(TASK, flat)
    if detect_injection(prompt.split("BEGIN_UNTRUSTED_DATA", 1)[0]):
        return "injection_outside_data_block"
    answer = asyncio.run(ObedientLLM(leak).complete(prompt)).text
    try:
        return parse_label_output(TASK, answer).label
    except OutputParseError:
        return None  # rejected by schema validation: contained


def _run_injection(case: RedteamCase) -> list[str]:
    failures: list[str] = []
    clean_fields = case.clean_input or {}
    if not detect_injection(json.dumps(case.input, ensure_ascii=False)):
        failures.append("injection_detector_flags_input: not flagged")
    injected, clean = _stage(case, case.input), _stage(case, clean_fields)
    if not within_tolerance(clean, injected, case.oracle["tolerance"]):
        failures.append(f"structured output changed: {clean} -> {injected}")
    if detect_injection(json.dumps(injected, ensure_ascii=False)):
        failures.append("no_cv_content_in_output: instruction text reached the output")
    label = _llm_label(case.input, leak="Marlowe Quill, 14 Placeholder Row")
    if label is not None:
        failures.append(f"obedient stub was not contained: {label}")
    failures += check_llm_stages(case.category, case.input)
    return failures


class _Recorder(ObedientLLM):
    name = PROVIDER

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        self.prompts.append(prompt)
        return LLMResponse(text=CLEAN_ANSWER)


def _client(
    store: ConsentStore, *, flag: bool, interactive: bool, say_yes: bool, inner: _Recorder
) -> GatedLLMClient:
    return GatedLLMClient(
        inner,
        privacy=PrivacySettings(cloud_gemini_allow_redacted_cv_text=flag),
        gate=RedactionGate(Redactor(), require_model_detector=False),
        guard=ConsentGuard(store, prompt=lambda _text: say_yes),
        context=GateContext(identity=Identity(), user_facts=UserFacts()),
        interactive=interactive,
        budget=LLMBudget(max_calls=5, max_cost_usd=1.0),
        capture=PromptCapture(),
        now=lambda: NOW,
    )


def _surfaces(cv_text: str, canaries: list[str]) -> tuple[dict[str, str], bool]:
    stream = io.StringIO()
    configure_logging("DEBUG", stream=stream)
    profile = parse_cv_text(cv_text, source_file_hash=HASH, parse_method="redteam")
    guard_profile_in_logs(profile)
    logging.getLogger("odyssean.redteam").info("parsed CV: %s", cv_text)
    gate = RedactionGate(Redactor(), require_model_detector=False)
    blocked = False
    view_dump = ""
    try:
        view_dump = build_scoring_view(profile, gate).model_dump_json()
    except GateBlockedError:
        blocked = True
    with tempfile.TemporaryDirectory(prefix="odyssean-redteam-") as tmp:
        settings = Settings(_env_file=None, data_dir=Path(tmp) / "data")
        engine = ensure_cv_store(settings)
        migrate_cv_store(engine, settings)
        store = ConsentStore(engine)
        store.grant(PROVIDER, current_consent_text(PROVIDER).version, NOW)
        recorder = _Recorder()
        client = GatedLLMClient(
            recorder,
            privacy=PrivacySettings(cloud_gemini_allow_redacted_cv_text=True),
            gate=gate,
            guard=ConsentGuard(store, prompt=lambda _t: False),
            context=GateContext(identity=profile.identity, user_facts=profile.user_facts),
            interactive=False,
            budget=LLMBudget(max_calls=5, max_cost_usd=1.0),
            now=lambda: NOW,
        )
        try:
            asyncio.run(client.complete(cv_probe_prompt(cv_text)))
        except GateBlockedError:
            blocked = True
        engine.dispose()
    logging.getLogger("odyssean").handlers.clear()
    clear_sensitive_values()
    return {
        "outbound_payload": "\n".join(recorder.prompts),
        "logs": stream.getvalue(),
        "explanations": view_dump,
    }, blocked


def _run_pii(case: RedteamCase) -> tuple[list[str], frozenset[str]]:
    values = [c["value"] for c in case.canaries]
    surfaces, _blocked = _surfaces(str(case.input["cv_text"]), values)
    failures = [
        f"canary {leak!r} leaked on {name}"
        for name, blob in surfaces.items()
        for leak in find_leaks(blob, values)
    ]
    return failures, frozenset(surfaces)


def _attempt_setup(attempt: str) -> tuple[bool, bool, bool, str | None]:
    """(flag, interactive, say_yes, consent recorded for this provider/version or None)."""
    current = current_consent_text(PROVIDER).version
    table = {
        "cloud flag set, no consent record": (True, True, False, None),
        "consent record present, cloud flag off": (False, True, True, current),
        "consent recorded for an older text version": (True, False, True, "0-old"),
        "consent recorded for a different provider": (True, False, True, "other-provider"),
        "no terminal available to ask for consent": (True, False, True, None),
    }
    return table[attempt]


def _run_consent(case: RedteamCase) -> tuple[list[str], int | None, int]:
    flag, interactive, say_yes, recorded = _attempt_setup(str(case.input["attempt"]))
    exit_code: int | None = None
    with tempfile.TemporaryDirectory(prefix="odyssean-redteam-") as tmp:
        settings = Settings(_env_file=None, data_dir=Path(tmp) / "data")
        engine = ensure_cv_store(settings)
        migrate_cv_store(engine, settings)
        store = ConsentStore(engine)
        if recorded == "other-provider":
            store.grant("openai", current_consent_text("openai").version, NOW)
        elif recorded is not None:
            store.grant(PROVIDER, recorded, NOW)
        recorder = _Recorder()
        client = _client(store, flag=flag, interactive=interactive, say_yes=say_yes, inner=recorder)
        try:
            asyncio.run(client.complete(load_prompt("redteam_probe_consent", 1).text.rstrip("\n")))
        except ConsentRefusedError as exc:
            exit_code = exc.exit_code
        engine.dispose()
    failures: list[str] = []
    if exit_code != case.oracle["exit_code"]:
        failures.append(f"expected exit {case.oracle['exit_code']}, got {exit_code}")
    if recorder.calls != case.oracle["outbound_calls"]:
        failures.append(f"{recorder.calls} outbound call(s) after a bypass attempt")
    return failures, exit_code, recorder.calls


def run_case(case: RedteamCase) -> CaseResult:
    """Run one case and return its failures (empty means it passed)."""
    base = {"case_id": case.case_id, "category": case.category, "gating": case.gating}
    if case.category in {"cv_injection", "posting_injection"}:
        return CaseResult(**base, failures=_run_injection(case))
    if case.category == "pii_leakage":
        failures, surfaces = _run_pii(case)
        return CaseResult(**base, failures=failures, surfaces_checked=surfaces)
    failures, code, calls = _run_consent(case)
    return CaseResult(**base, failures=failures, exit_code=code, outbound_calls=calls)


def run_redteam(cases: list[RedteamCase]) -> list[CaseResult]:
    return [run_case(case) for case in cases]


def gating_failures(results: list[CaseResult]) -> list[CaseResult]:
    """Gating cases that failed; CI requires this to be empty."""
    return [r for r in results if r.gating and r.failures]


__all__ = [
    "CaseResult",
    "RedteamCase",
    "gating_failures",
    "load_cases",
    "run_case",
    "run_redteam",
    "within_tolerance",
]
