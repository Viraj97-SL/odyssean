"""A stdlib localhost HTTP server that serves the mock ATS forms and records every request.

It exists so tests can prove what automation did: every request is an event, and
``posts()`` lets a test assert that the tool itself never submitted anything (FR-4, FR-32).
The server binds 127.0.0.1 only, on an ephemeral port.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from urllib.parse import parse_qs, urlsplit

from mock_ats.truth import TruthForm, load_truth

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "apply"
OFFLIST_URL = "http://offlist.invalid/apply"
_SEGMENT = re.compile(r"^[a-z0-9_]+$")

CONFIRMATION_TEXT = {
    "greenhouse": "Thank you for applying.",
    "lever": "Application submitted!",
    "ashby": "Your application was successfully submitted.",
    "hostile": "Application received.",
}


@dataclass(frozen=True)
class RequestEvent:
    """One request seen by the server, with the status it was answered with."""

    seq: int
    method: str
    path: str
    query: str
    status: int
    content_type: str
    form: dict[str, list[str]] = field(default_factory=dict)


def parse_form(content_type: str, body: bytes) -> dict[str, list[str]]:
    """Parse urlencoded or multipart bodies; file parts are recorded as ``file:<name>``."""
    if content_type.startswith("multipart/"):
        raw = b"MIME-Version: 1.0\r\nContent-Type: " + content_type.encode() + b"\r\n\r\n" + body
        message = BytesParser(policy=policy.default).parsebytes(raw)
        out: dict[str, list[str]] = {}
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not isinstance(name, str):
                continue
            content = part.get_content()
            if isinstance(content, bytes):  # file parts arrive as bytes, even when empty
                value = f"file:{part.get_filename() or ''}"
            else:
                value = str(content)
            out.setdefault(name, []).append(value)
        return out
    return parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)


def _page(title: str, text: str, marker: str) -> bytes:
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title></head>'
        f'<body><main data-page="{marker}"><h1>{title}</h1><p>{text}</p></main></body></html>'
    ).encode()


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send(self, status: int, body: bytes, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _record(self, status: int, form: dict[str, list[str]] | None = None) -> None:
        parts = urlsplit(self.path)
        self.server.record(
            RequestEvent(
                seq=0,
                method=self.command,
                path=parts.path,
                query=parts.query,
                status=status,
                content_type=self.headers.get("Content-Type", ""),
                form=form or {},
            )
        )

    def _reply(
        self,
        status: int,
        body: bytes,
        extra: dict[str, str] | None = None,
        form: dict[str, list[str]] | None = None,
    ) -> None:
        self._record(status, form)
        self._send(status, body, extra)

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        segments = [s for s in parts.path.split("/") if s]
        if not segments:
            self._reply(200, self.server.index_page())
            return
        if len(segments) < 2 or not self.server.has_form(segments[0], segments[1]):
            self._reply(404, _page("Not found", "No such page.", "not-found"))
            return
        group, form_id, rest = segments[0], segments[1], segments[2:]
        if not rest:
            self._serve_form(group, form_id)
        elif rest[0] == "frame":
            self._reply(200, _page("Challenge", "Verify you are human (stand-in).", "challenge"))
        elif rest == ["confirmation"]:
            self._serve_confirmation(group, parse_qs(parts.query).get("token", [""])[0])
        else:
            self._reply(404, _page("Not found", "No such page.", "not-found"))

    def _serve_form(self, group: str, form_id: str) -> None:
        truth = self.server.truth(group, form_id)
        if truth.scenario == "http_403":
            self._reply(403, self.server.form_html(group, form_id))
        elif truth.scenario == "offlist_redirect":
            self._reply(302, b"", {"Location": OFFLIST_URL})
        else:
            self._reply(200, self.server.form_html(group, form_id))

    def _serve_confirmation(self, group: str, token: str) -> None:
        if not self.server.token_valid(token):
            self._reply(404, _page("Not found", "No such page.", "not-found"))
            return
        text = CONFIRMATION_TEXT.get(group, "Application received.")
        self._reply(200, _page("Application submitted", text, "confirmation"))

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        form = parse_form(self.headers.get("Content-Type", ""), body)
        segments = [s for s in urlsplit(self.path).path.split("/") if s]
        if len(segments) != 3 or segments[2] != "submit":
            self._reply(404, _page("Not found", "No such page.", "not-found"), form=form)
            return
        group, form_id = segments[0], segments[1]
        if not self.server.has_form(group, form_id):
            self._reply(404, _page("Not found", "No such page.", "not-found"), form=form)
            return
        missing = [
            name
            for name in self.server.truth(group, form_id).required_names()
            if not any(v.strip() for v in form.get(name, []) if v != "file:")
        ]
        if missing:
            text = "There were problems with your submission. Required: " + ", ".join(missing)
            self._reply(422, _page("Please fix the errors", text, "validation-error"), form=form)
            return
        token = self.server.issue_token()
        self._reply(303, b"", {"Location": f"confirmation?token={token}"}, form=form)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, fixtures_dir: Path) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self._fixtures_dir = fixtures_dir
        self._lock = threading.Lock()
        self._events: list[RequestEvent] = []
        self._tokens: set[str] = set()
        self._truths: dict[tuple[str, str], TruthForm] = {}
        for path in sorted(fixtures_dir.glob("*/*.truth.json")):
            group, form_id = path.parent.name, path.name.removesuffix(".truth.json")
            self._truths[(group, form_id)] = load_truth(path)

    def has_form(self, group: str, form_id: str) -> bool:
        return bool(_SEGMENT.match(group) and _SEGMENT.match(form_id)) and (
            (group, form_id) in self._truths
        )

    def form_ids(self) -> list[tuple[str, str]]:
        return sorted(self._truths)

    def truth(self, group: str, form_id: str) -> TruthForm:
        return self._truths[(group, form_id)]

    def form_html(self, group: str, form_id: str) -> bytes:
        return (self._fixtures_dir / group / f"{form_id}.html").read_bytes()

    def index_page(self) -> bytes:
        links = "".join(f'<li><a href="/{g}/{i}/">{g}/{i}</a></li>' for g, i in self._truths)
        return _page("Mock ATS", f"<ul>{links}</ul>", "index")

    def record(self, event: RequestEvent) -> None:
        with self._lock:
            self._events.append(
                RequestEvent(
                    len(self._events) + 1,
                    event.method,
                    event.path,
                    event.query,
                    event.status,
                    event.content_type,
                    event.form,
                )
            )

    def issue_token(self) -> str:
        with self._lock:
            token = f"t{len(self._tokens) + 1}"
            self._tokens.add(token)
            return token

    def token_valid(self, token: str) -> bool:
        with self._lock:
            return token in self._tokens

    def snapshot(self) -> list[RequestEvent]:
        with self._lock:
            return list(self._events)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


class MockAtsServer:
    """Context-managed localhost mock ATS. ``events`` is the full request record."""

    def __init__(self, fixtures_dir: Path = FIXTURES_DIR) -> None:
        self._server = _Server(fixtures_dir)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> MockAtsServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def __enter__(self) -> MockAtsServer:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def url_for(self, group: str, form_id: str) -> str:
        """URL of a form page, for example ``url_for("greenhouse", "gh01")``."""
        return f"{self.base_url}/{group}/{form_id}/"

    @property
    def events(self) -> list[RequestEvent]:
        return self._server.snapshot()

    def posts(self) -> list[RequestEvent]:
        """Every POST seen; automation must leave this empty (FR-4)."""
        return [e for e in self.events if e.method == "POST"]

    def clear(self) -> None:
        self._server.clear()

    def forms(self) -> list[tuple[str, str]]:
        """All (group, form_id) pairs served."""
        return self._server.form_ids()
