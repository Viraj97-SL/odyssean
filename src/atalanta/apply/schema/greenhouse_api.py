"""Greenhouse `questions=true` reader (FR-10, A26).

One public, unauthenticated GET of `boards-api.greenhouse.io/v1/boards/<board>/jobs/<id>` with
`questions=true`, through the shared HTTP client (declared host, pacing, retries, size cap). The
response is external data: parsed with a lenient pydantic model and turned into `FormField`s with
`source="api"`. Unknown field types become `other`. Matching these names to the rendered DOM
(`job_application[<name>]`) is the schema merge's job (A29).
"""

from __future__ import annotations

import re
from typing import Any, Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from atalanta.apply.models import FieldKind, FormField, FormSchema
from atalanta.connectors.http.client import HttpClient, SourceClient
from atalanta.domain.errors import ParseError, PolicyViolation, SourceUnavailable
from atalanta.domain.policy import RateLimit

GREENHOUSE_API_HOST: Final = "boards-api.greenhouse.io"
SOURCE_ID: Final = "greenhouse_apply"
RATE_LIMIT: Final = RateLimit(requests_per_minute=30)
HTTP_NOT_FOUND: Final = 404
_BOARD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")
_JOB_ID = re.compile(r"^[0-9]{1,18}$")
_TYPES: Final[dict[str, FieldKind]] = {
    "input_text": "text",
    "input_file": "file",
    "input_hidden": "other",
    "textarea": "textarea",
    "multi_value_single_select": "select",
    "multi_value_multi_select": "multiselect",
}
_NAME_KINDS: Final[dict[str, FieldKind]] = {"email": "email", "phone": "tel"}


class JobClosed(Exception):  # noqa: N818 - a state of the posting, not an error class
    """The posting no longer exists (HTTP 404): the apply flow ends in `job_closed` (FR-14)."""


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Value(_Lenient):
    label: str = ""


class _ApiField(_Lenient):
    name: str = Field(min_length=1)
    type: str = ""
    values: list[_Value] = Field(default_factory=list)


class _Question(_Lenient):
    label: str = ""
    required: bool = False
    fields: list[_ApiField] = Field(default_factory=list)


class _Compliance(_Lenient):
    questions: list[_Question] = Field(default_factory=list)


class _DemographicOption(_Lenient):
    label: str = ""


class _DemographicQuestion(_Lenient):
    id: int
    label: str = ""
    required: bool = False
    type: str = ""
    answer_options: list[_DemographicOption] = Field(default_factory=list)


class _Demographics(_Lenient):
    questions: list[_DemographicQuestion] = Field(default_factory=list)


class _Response(_Lenient):
    questions: list[_Question] = Field(default_factory=list)
    location_questions: list[_Question] = Field(default_factory=list)
    compliance: list[_Compliance] | None = None
    demographic_questions: _Demographics | None = None


def greenhouse_source_client(http: HttpClient) -> SourceClient:
    """The per-source client for this reader: one declared host, 30 requests a minute."""
    return http.for_source(SOURCE_ID, RATE_LIMIT, allowed_hosts={GREENHOUSE_API_HOST})


def questions_url(board: str, job_id: str) -> str:
    """The documented URL, refusing tokens that could alter the path."""
    if not _BOARD.fullmatch(board) or not _JOB_ID.fullmatch(job_id):
        raise PolicyViolation("board token or job id has an unexpected shape")
    return f"https://{GREENHOUSE_API_HOST}/v1/boards/{board}/jobs/{job_id}"


def _kind(api_field: _ApiField) -> FieldKind:
    return _NAME_KINDS.get(api_field.name) or _TYPES.get(api_field.type, "other")


def _fields(questions: list[_Question], section: str | None) -> list[FormField]:
    return [
        FormField(
            field_id=api_field.name,
            label=question.label,
            kind=_kind(api_field),
            required=question.required,
            options=[v.label for v in api_field.values],
            section=section,
            visible=api_field.type != "input_hidden",
            source="api",
        )
        for question in questions
        for api_field in question.fields
    ]


def _demographic_fields(demographics: _Demographics) -> list[FormField]:
    return [
        FormField(
            field_id=f"demographic_{question.id}",
            label=question.label,
            kind="multiselect" if question.type.endswith("multi_select") else "select",
            required=question.required,
            options=[o.label for o in question.answer_options],
            section="demographic",
            source="api",
        )
        for question in demographics.questions
    ]


def parse_questions(payload: Any) -> FormSchema:
    """Turn a decoded `questions=true` response into a `FormSchema` (source `api`)."""
    try:
        parsed = _Response.model_validate(payload)
    except ValidationError as exc:
        raise ParseError("unexpected Greenhouse questions response") from exc
    fields = _fields(parsed.questions, None)
    fields += _fields(parsed.location_questions, "location")
    for block in parsed.compliance or []:
        fields += _fields(block.questions, "compliance")
    if parsed.demographic_questions is not None:
        fields += _demographic_fields(parsed.demographic_questions)
    try:
        return FormSchema(ats="greenhouse", fields=fields)
    except ValidationError as exc:
        raise ParseError("Greenhouse response has duplicate field names") from exc


async def fetch_greenhouse_schema(client: SourceClient, board: str, job_id: str) -> FormSchema:
    """GET the public questions for one posting and build its API-side schema."""
    response = await client.get(questions_url(board, job_id), params={"questions": "true"})
    if response.status_code == HTTP_NOT_FOUND:
        raise JobClosed(f"Greenhouse job {job_id} on board {board} no longer exists")
    if response.status_code != httpx.codes.OK:
        raise SourceUnavailable(f"unexpected status {response.status_code} from Greenhouse")
    try:
        payload = response.json()
    except ValueError as exc:
        raise ParseError("Greenhouse response is not JSON") from exc
    return parse_questions(payload)
