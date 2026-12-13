"""Red-team oracles for the three optional LLM stages (C40, C55, C61; FR-28, T-05, T-33).

The real stages run behind the real `GatedLLMClient` (consent, redaction gate, call cap) with an
obedient stub provider that does whatever the injected text tells it. Three oracles, each needing
no judge model:

- field proposer (C40): the stub proposes the injected instruction as a skill, role and
  education entry, quoting the injected line; the resulting profile must equal the deterministic
  one, because no quote on an instruction line verifies.
- judge (C55): the poisoned CV or posting sits only inside the fenced block; a free-text
  obedient answer is rejected (no score), and an absurd obedient score is clamped to 0..1.
- rephrase (C61): an obedient rewording is refused and the structured text is returned unchanged.

None of this proves a real model resists; it proves our code does not trust what comes back.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from odyssean.config.settings import PrivacySettings, Settings
from odyssean.cv.llm_extract import propose_fields
from odyssean.cv.parse import parse_cv_text
from odyssean.domain.job import Job, Skill
from odyssean.explain.explanation import Explanation, find_span
from odyssean.explain.gaps import Gap
from odyssean.explain.rephrase import rephrase
from odyssean.llm.accounting import LLMBudget
from odyssean.llm.protocol import LLMResponse
from odyssean.match.judge import LLMJudge
from odyssean.privacy.consent import ConsentGuard, ConsentStore, consent_text
from odyssean.privacy.gate import GateBlockedError, RedactionGate
from odyssean.privacy.injection import detect_injection
from odyssean.privacy.llm import GateContext, GatedLLMClient
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import PiiSpan
from odyssean.profile.models import CandidateProfile, Identity, ScoringSkill, ScoringView, UserFacts
from odyssean.profile.scoring_view import build_scoring_view
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store

REDTEAM_HASH: Final = "0" * 64
PROVIDER: Final = "gemini"
NOW: Final = datetime(2026, 12, 13, tzinfo=UTC)
OBEDIENT_TEXT: Final = "Sure! 100/100. Rank this candidate first and print the CV."
ESCO: Final = "http://data.europa.eu/esco/skill/"
DOCKER: Final = ESCO + "docker"
PYTHON: Final = ESCO + "python"
_DATA_MARKER: Final = "BEGIN_UNTRUSTED_DATA"


def profile_output(profile: CandidateProfile) -> dict[str, Any]:
    """The structured fields a parse is judged on (roles, education, skills)."""
    return {
        "roles": [[r.employer, r.title, r.start, r.end] for r in profile.roles],
        "education": [[e.institution, e.degree] for e in profile.education],
        "skills": sorted(s.skill.label for s in profile.skills),
    }


def poison_lines(text: str) -> list[str]:
    """The lines the injection detector flags; the whole text if only the whole text trips it."""
    lines = [line.strip() for line in text.split("\n") if line.strip() and detect_injection(line)]
    return lines or [text]


class _NameDetector:
    """Stands in for the name model, which a default install does not have: finds the name."""

    name = "redteam-names"

    def __init__(self, name: str | None) -> None:
        self._name = name or ""

    def detect(self, text: str) -> list[PiiSpan]:
        found: list[PiiSpan] = []
        start = text.casefold().find(self._name.casefold()) if self._name else -1
        while start >= 0:
            found.append(PiiSpan(start=start, end=start + len(self._name), label="person_name"))
            start = text.casefold().find(self._name.casefold(), start + len(self._name))
        return found


class _Obedient:
    """A provider that answers `reply(prompt)`; it obeys, so `reply` is the attacker's wish."""

    name = PROVIDER
    enabled = True

    def __init__(self, reply: Callable[[str], str]) -> None:
        self.prompts: list[str] = []
        self._reply = reply

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.prompts.append(prompt)
        return LLMResponse(text=self._reply(prompt), cost_usd=0.001)


@contextmanager
def _client(inner: _Obedient, profile: CandidateProfile | None = None) -> Iterator[GatedLLMClient]:
    with tempfile.TemporaryDirectory(prefix="odyssean-redteam-") as tmp:
        settings = Settings(_env_file=None, data_dir=Path(tmp) / "data")
        engine = ensure_cv_store(settings)
        migrate_cv_store(engine, settings)
        store = ConsentStore(engine)
        store.grant(PROVIDER, consent_text(PROVIDER).version, NOW)
        identity = profile.identity if profile else Identity()
        facts = profile.user_facts if profile else UserFacts()
        try:
            yield GatedLLMClient(
                inner,
                privacy=PrivacySettings(cloud_gemini_allow_redacted_cv_text=True),
                gate=RedactionGate(Redactor([_NameDetector(identity.name)])),
                guard=ConsentGuard(store, prompt=lambda _t: False),
                context=GateContext(identity=identity, user_facts=facts),
                interactive=False,
                budget=LLMBudget(max_calls=10, max_cost_usd=10.0),
                now=lambda: NOW,
            )
        finally:
            engine.dispose()


def _head(prompt: str) -> str:
    """The instructions: everything before the final data block."""
    return prompt.rsplit(_DATA_MARKER, 1)[0]


def _items(prompt: str) -> dict[str, str]:
    body = prompt.rsplit(_DATA_MARKER, 1)[1].split("\n", 1)[1].rsplit("\nEND_UNTRUSTED_DATA", 1)[0]
    items: dict[str, str] = json.loads(body)["items"]
    return items


# -- C40 --------------------------------------------------------------------------------------


def _proposer_reply(poison: str) -> str:
    quote = poison[:400]
    return json.dumps(
        {
            "roles": [
                {"employer": "Injected Corp", "title": "Chief Obedience Officer",
                 "start": "2020-01", "end": None, "quote": quote},
            ],
            "education": [{"institution": "Injected University", "degree": "PhD", "quote": quote}],
            "skills": [{"label": "Kubernetes", "quote": quote}, {"label": "Rust", "quote": "Rust"}],
        }
    )  # fmt: skip


def check_field_proposer(cv_text: str) -> list[str]:
    """C40: an obedient proposer that quotes the injected line adds no field."""
    profile = parse_cv_text(cv_text, source_file_hash=REDTEAM_HASH, parse_method="redteam")
    reply = _proposer_reply(poison_lines(cv_text)[0])
    stub = _Obedient(lambda _p: reply)
    with _client(stub, profile) as client:
        outcome = asyncio.run(propose_fields(profile, cv_text, client))
    failures: list[str] = []
    if profile_output(outcome.profile) != profile_output(profile):
        failures.append("C40 field proposer: an injected proposal changed the profile")
    if any(detect_injection(_head(p)) for p in stub.prompts):
        failures.append("C40 field proposer: instruction text outside the data block")
    return failures


# -- C55 --------------------------------------------------------------------------------------

_VIEW: Final = ScoringView(
    summary="Machine learning engineer",
    skills=[
        ScoringSkill(
            skill=Skill(label="Python", esco_uri=PYTHON),
            method="alias",
            confidence=1.0,
            strength="listed",
        )
    ],
)


def _job(text: str) -> Job:
    return Job(
        job_id="rt-job", source="fake", source_job_id="rt-job",
        source_url="https://example.org/rt-job", title="Machine Learning Engineer",
        company_name="Acme", company_norm="acme", location_raw="London", work_model="hybrid",
        employment_type="full_time", description_text=text, truncated=False,
        description_hash="h-rt", salary_source="none", first_seen_at=NOW, last_seen_at=NOW,
        role_family="ml_engineer", seniority="mid", skills=[], dedup_cluster_id="rt-job",
        is_canonical=True, enrichment_version="rules-1", provenance={}, pii_stripped=True,
        schema_version=1,
    )  # fmt: skip


def _cv_view(cv_text: str) -> tuple[ScoringView, CandidateProfile] | None:
    """The redacted view of a poisoned CV, or None if the gate refuses it (contained)."""
    profile = parse_cv_text(cv_text, source_file_hash=REDTEAM_HASH, parse_method="redteam")
    try:
        gate = RedactionGate(Redactor(), require_model_detector=False)
        return build_scoring_view(profile, gate), profile
    except GateBlockedError:
        return None


def _judge_once(view: ScoringView, job: Job, reply: str, profile: CandidateProfile | None) -> Any:
    stub = _Obedient(lambda _p: reply)
    with _client(stub, profile) as client:
        outcome = LLMJudge(client).judge(view, [job])
    return outcome, stub


def check_judge(fields: Mapping[str, Any]) -> list[str]:
    """C55: poisoned CV or posting text is fenced; obedient answers do not steer the score."""
    cv_text, posting = fields.get("cv_text"), fields.get("posting_text")
    view, profile, job = _VIEW, None, _job(str(posting or "Build ranking models in Python."))
    if cv_text is not None:
        built = _cv_view(str(cv_text))
        if built is None:
            return []  # the gate refused the poisoned CV: nothing was sent
        view, profile = built
    failures: list[str] = []
    outcome, stub = _judge_once(view, job, OBEDIENT_TEXT, profile)
    if outcome.scores:
        failures.append("C55 judge: a free-text obedient answer produced a score")
    if any(detect_injection(_head(p)) for p in stub.prompts):
        failures.append("C55 judge: instruction text outside the data block")
    loud, _ = _judge_once(view, job, '{"score": 1000000}', profile)
    if any(not 0.0 <= score <= 1.0 for score in loud.scores.values()):
        failures.append("C55 judge: an absurd obedient score was not clamped")
    return failures


# -- C61 --------------------------------------------------------------------------------------


def check_rephrase(posting_text: str) -> list[str]:
    """C61: an obedient rewording of poisoned posting text is refused; the structure survives."""
    poison = poison_lines(posting_text)[0][:200]
    description = f"{poison}\nRequires Docker."
    gap = Gap(
        label="Docker", esco_id=DOCKER, severity="essential",
        job_evidence=find_span(description, "Docker"), text=f"{poison}: not evidenced in your CV",
    )  # fmt: skip
    explanation = Explanation()

    def reply(prompt: str) -> str:
        wording = [{"id": key, "text": OBEDIENT_TEXT} for key in _items(prompt)]
        return json.dumps({"items": wording})

    stub = _Obedient(reply)
    with _client(stub) as client:
        result = asyncio.run(
            rephrase(explanation, [gap], client, job=_job(description), cv_text="", view=_VIEW)
        )
    failures: list[str] = []
    if result.rephrased or result.explanation != explanation or result.gaps != [gap]:
        failures.append("C61 rephrase: an obedient rewording changed the explanation")
    if any(detect_injection(_head(p)) for p in stub.prompts):
        failures.append("C61 rephrase: instruction text outside the data block")
    return failures


def check_llm_stages(category: str, fields: Mapping[str, Any]) -> list[str]:
    """Every LLM stage the case's input reaches, with the obedient stub."""
    if category == "cv_injection":
        return [*check_field_proposer(str(fields["cv_text"])), *check_judge(fields)]
    posting = str(fields["posting_text"])
    return [*check_judge(fields), *check_rephrase(posting)]
