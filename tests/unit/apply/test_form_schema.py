"""FR-10 (AC-10), A26: Greenhouse `questions=true` reader, a GET through the shared client."""

import json
from pathlib import Path

import httpx
import pytest

from atalanta.apply.http import make_apply_http_client
from atalanta.apply.readonly import SubmitApiForbidden
from atalanta.apply.schema.greenhouse_api import (
    JobClosed,
    fetch_greenhouse_schema,
    greenhouse_source_client,
    parse_questions,
    questions_url,
)
from atalanta.connectors.http.client import SourceClient
from atalanta.domain.errors import ParseError, PolicyViolation, SourceUnavailable

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "apply" / "greenhouse" / "api"


def _fixture(name: str) -> dict[str, object]:
    data: dict[str, object] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


class Recorder:
    def __init__(self, response: httpx.Response) -> None:
        self.requests: list[httpx.Request] = []
        self._response = response

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._response


def _client(response: httpx.Response) -> tuple[Recorder, SourceClient]:
    recorder = Recorder(response)
    shared = make_apply_http_client(httpx.MockTransport(recorder))
    return recorder, greenhouse_source_client(shared)


async def test_greenhouse_questions_get_via_shared_client() -> None:
    """AC-10: one GET with questions=true, on the declared host, builds an API-sourced schema."""
    recorder, client = _client(httpx.Response(200, json=_fixture("gh01.questions.json")))
    schema = await fetch_greenhouse_schema(client, "northwind", "4000001")
    (request,) = recorder.requests
    assert request.method == "GET"
    assert request.url.host == "boards-api.greenhouse.io"
    assert request.url.path == "/v1/boards/northwind/jobs/4000001"
    assert request.url.params["questions"] == "true"
    assert request.headers["user-agent"].startswith("atalanta/")
    assert [f.field_id for f in schema.fields][:3] == ["first_name", "last_name", "email"]
    assert {f.source for f in schema.fields} == {"api"}


def test_field_kinds_required_and_options_come_from_the_api() -> None:
    """AC-10: kinds, required flags and options are read from the response."""
    schema = parse_questions(_fixture("gh04.questions.json"))
    by_id = {f.field_id: f for f in schema.fields}
    assert by_id["email"].kind == "email"
    assert by_id["phone"].kind == "tel"
    assert by_id["resume"].kind == "file"
    assert by_id["resume"].required
    assert by_id["question_9001"].kind == "multiselect"
    assert by_id["question_9001"].options == ["Machine learning", "Data engineering", "Research"]
    assert by_id["question_9002"].kind == "textarea"
    assert by_id["question_9003"].visible is False


def test_compliance_location_and_demographic_questions_are_included_with_sections() -> None:
    """AC-10: every question block of the response becomes fields with its section."""
    sections = {
        f.field_id: f.section for f in parse_questions(_fixture("gh04.questions.json")).fields
    }
    assert sections["location"] == "location"
    assert sections["veteran_status"] == "compliance"
    assert sections["demographic_77"] == "demographic"
    assert sections["first_name"] is None


def test_resume_has_a_file_and_a_text_field() -> None:
    """AC-10: Greenhouse's resume question yields two fields; both are kept."""
    schema = parse_questions(_fixture("gh01.questions.json"))
    kinds = {f.field_id: f.kind for f in schema.fields}
    assert kinds["resume"] == "file"
    assert kinds["resume_text"] == "textarea"


def test_malformed_response_is_a_parse_error() -> None:
    """External data is untrusted: wrong shapes and duplicate names raise ParseError."""
    with pytest.raises(ParseError):
        parse_questions({"questions": "not a list"})
    twice = {"questions": [{"label": "A", "fields": [{"name": "a"}, {"name": "a"}]}]}
    with pytest.raises(ParseError, match="duplicate"):
        parse_questions(twice)


async def test_closed_posting_and_server_errors_are_distinguished() -> None:
    """FR-14: a 404 means the job is closed; a 5xx is an unavailable source."""
    _, closed = _client(httpx.Response(404))
    with pytest.raises(JobClosed):
        await fetch_greenhouse_schema(closed, "northwind", "1")
    _, broken = _client(httpx.Response(418))
    with pytest.raises(SourceUnavailable):
        await fetch_greenhouse_schema(broken, "northwind", "1")


@pytest.mark.parametrize(
    ("board", "job_id"),
    [("../x", "1"), ("a/b", "1"), ("northwind", "1/../2"), ("northwind", "abc"), ("", "1")],
)
def test_url_tokens_that_could_change_the_path_are_refused(board: str, job_id: str) -> None:
    """T-25: board and job tokens are validated before a URL is built."""
    with pytest.raises(PolicyViolation):
        questions_url(board, job_id)


async def test_only_the_declared_host_is_contactable() -> None:
    """The reader's client declares exactly one host."""
    recorder, client = _client(httpx.Response(200, json={}))
    with pytest.raises(PolicyViolation):
        await client.get("https://example.com/v1/boards/x/jobs/1")
    assert recorder.requests == []


async def test_apply_http_client_refuses_writes_and_credentials() -> None:
    """FR-5 (A09 follow-up): every apply HTTP client is read-only."""
    shared = make_apply_http_client(httpx.MockTransport(Recorder(httpx.Response(200))))
    url = "https://boards-api.greenhouse.io/v1/boards/x/jobs/1"
    with pytest.raises(SubmitApiForbidden):
        await shared.send(httpx.Request("POST", url))
    keyed = greenhouse_source_client(shared)
    with pytest.raises(SubmitApiForbidden):
        await keyed.get(url, headers={"Authorization": "Basic x"})
