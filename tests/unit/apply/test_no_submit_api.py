"""A09 (FR-5; AC-5): no ATS submit API call, no employer credentials, GET-only HTTP."""

import ast
from pathlib import Path

import httpx
import pytest

from odyssean.apply.readonly import ReadOnlyTransport, SubmitApiForbidden, check_request

SRC = Path(__file__).resolve().parents[3] / "src" / "odyssean"
APPLY = SRC / "apply"
WRITE_VERBS = {"post", "put", "patch", "delete"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
GUARD_MODULE = APPLY / "readonly.py"  # defines the markers it enforces; reviewed, not scanned
FORBIDDEN_TEXT = ("applicationForm.submit", "ApiSubmitSingleApplicationForm")


def scan_source(label: str, code: str, *, in_apply: bool) -> list[str]:
    """Static scan for submit-API use. `in_apply` enables the strict write-verb rules."""
    problems: list[str] = []
    for node in ast.walk(ast.parse(code)):
        line = getattr(node, "lineno", 0)
        where = f"{label}:{line}"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if any(text.lower() in node.value.lower() for text in FORBIDDEN_TEXT):
                problems.append(f"{where}: submit endpoint reference {node.value[:40]!r}")
            if in_apply and node.value.strip().upper() in WRITE_METHODS:
                problems.append(f"{where}: write method string {node.value!r}")
            if in_apply and node.value.strip().lower() in {"authorization", "x-api-key"}:
                problems.append(f"{where}: credential header {node.value!r}")
        if in_apply and isinstance(node, ast.Attribute) and node.attr.lower() in WRITE_VERBS:
            problems.append(f"{where}: write verb .{node.attr}")
        if in_apply and isinstance(node, ast.keyword) and node.arg in {"auth", "method"}:
            problems.append(f"{where}: keyword {node.arg}=")
    return problems


INJECTED = [
    "client.post('https://boards-api.greenhouse.io/v1/boards/x/jobs/1', data=d)",
    "httpx.put('https://api.lever.co/v0/postings/x/1')",
    "requests.patch(url)",
    "client.request('POST', url)",
    "client.request(method='post', url=url)",
    "client.stream('Put', url)",
    "client.build_request(method=verb, url=url)",
    "client.get(url, headers={'Authorization': 'Basic abc'})",
    "client.get(url, headers={'authorization': key})",
    "client.get(url, headers={'X-Api-Key': key})",
    "client.get(url, auth=('key', ''))",
    "q = 'mutation applicationForm.submit { x }'",
    "OP = 'ApiSubmitSingleApplicationFormAction'",
]


@pytest.mark.parametrize("code", INJECTED)
def test_scan_flags_each_injected_submit_path(code: str) -> None:
    """FR-5: every way to POST or PUT or authenticate to an ATS is caught in the apply package."""
    assert scan_source("src/odyssean/apply/x.py", code, in_apply=True)


def test_scan_allows_plain_get_of_public_data() -> None:
    code = "resp = client.get('https://boards-api.greenhouse.io/v1/boards/x/jobs')\n"
    assert scan_source("src/odyssean/apply/x.py", code, in_apply=True) == []


def test_scan_real_tree_is_clean() -> None:
    """FR-5: nothing in the shipped source submits to or authenticates against an ATS."""
    problems: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if path == GUARD_MODULE:
            continue
        in_apply = APPLY in path.parents
        code = path.read_text(encoding="utf-8")
        problems += scan_source(path.relative_to(SRC).as_posix(), code, in_apply=in_apply)
    assert problems == []


# ---- runtime test double ----

SUBMIT_REQUESTS = [
    ("POST", "https://boards-api.greenhouse.io/v1/boards/acme/jobs/1"),
    ("PUT", "https://boards-api.greenhouse.io/v1/boards/acme/jobs/1"),
    ("POST", "https://api.lever.co/v0/postings/acme/uuid"),
    ("POST", "https://api.ashbyhq.com/applicationForm.submit"),
    (
        "POST",
        "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiSubmitSingleApplicationFormAction",
    ),
    ("PATCH", "https://jobs.lever.co/acme/1"),
    ("DELETE", "https://jobs.lever.co/acme/1"),
    ("post", "https://boards.greenhouse.io/acme/jobs/1"),
    ("GET", "https://api.ashbyhq.com/applicationForm.submit"),
]


@pytest.mark.parametrize(("method", "url"), SUBMIT_REQUESTS)
def test_scan_and_double(method: str, url: str) -> None:
    """FR-5: the HTTP double raises on submit-type calls; the inner transport is never reached."""
    reached: list[httpx.Request] = []

    def inner(request: httpx.Request) -> httpx.Response:
        reached.append(request)
        return httpx.Response(200)

    transport = ReadOnlyTransport(httpx.MockTransport(inner))
    with httpx.Client(transport=transport) as client, pytest.raises(SubmitApiForbidden):
        client.request(method, url)
    assert reached == []


def test_authorization_header_refused_even_on_get() -> None:
    """FR-5: no employer API keys are ever sent."""
    with pytest.raises(SubmitApiForbidden):
        check_request(
            "GET", "https://boards-api.greenhouse.io/v1/boards/x/jobs", {"Authorization": "x"}
        )
    with pytest.raises(SubmitApiForbidden):
        check_request("GET", "https://api.lever.co/v0/postings/x", {"authorization": "x"})


def test_get_of_public_job_data_passes_through() -> None:
    transport = ReadOnlyTransport(
        httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": 1}))
    )
    with httpx.Client(transport=transport) as client:
        assert client.get("https://boards-api.greenhouse.io/v1/boards/x/jobs").json() == {"ok": 1}
        assert client.head("https://api.lever.co/v0/postings/x").status_code == 200


async def test_async_transport_denies_post() -> None:
    from odyssean.apply.readonly import AsyncReadOnlyTransport

    transport = AsyncReadOnlyTransport(httpx.MockTransport(lambda r: httpx.Response(200)))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(SubmitApiForbidden):
            await client.post("https://api.lever.co/v0/postings/x/1", json={})
        assert (await client.get("https://api.lever.co/v0/postings/x")).status_code == 200
