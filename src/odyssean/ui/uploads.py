"""CV upload guard and endpoint (FR-1, FR-31, T-36, C74).

The body-size limit is enforced before anything reads the body: the CSRF dependency parses
form fields, which would otherwise spool a huge multipart upload first. `UploadLimit` is an ASGI
middleware that answers 413 when `Content-Length` exceeds the CV limit plus multipart framing,
and 411 when a multipart request has no length (the server enforces the declared length, so a
client cannot send more than it declared). The endpoint then applies the same `validate_cv` as
the CLI (size, type, magic bytes, page count, active content), so both paths share one rule set
(C15, C18). It validates and reports; storing and the parse report belong to the CV pages (C76).
"""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, File, HTTPException, UploadFile
from starlette.types import ASGIApp, Receive, Scope, Send

from odyssean.config.settings import CVSettings
from odyssean.cv.ingest import check_size, validate_cv
from odyssean.domain.errors import (
    ConfigurationError,
    CVActiveContent,
    CVBadMagic,
    CVTooLarge,
    CVTooManyPages,
    CVUnsupportedType,
    CVValidationError,
)

MULTIPART_OVERHEAD_BYTES: Final = 64 * 1024  # boundaries and headers around the file bytes
UPLOAD_PATH: Final = "/cv/upload"
_BODY_METHODS: Final = frozenset({"POST", "PUT", "PATCH"})
_STATUS: Final[dict[type[CVValidationError], int]] = {
    CVTooLarge: 413,
    CVUnsupportedType: 415,
    CVBadMagic: 422,
    CVTooManyPages: 422,
    CVActiveContent: 422,
}


async def _refuse(send: Send, status: int, text: str) -> None:
    payload = text.encode()
    headers = [(b"content-type", b"text/plain; charset=utf-8")]
    headers.append((b"content-length", str(len(payload)).encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


class UploadLimit:
    """Refuse oversized or length-less multipart bodies before they are read."""

    def __init__(self, app: ASGIApp, limits: CVSettings) -> None:
        self.app = app
        self.ceiling = limits.max_bytes + MULTIPART_OVERHEAD_BYTES

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in _BODY_METHODS:
            headers = dict(scope["headers"])
            if headers.get(b"content-type", b"").startswith(b"multipart/form-data"):
                length = headers.get(b"content-length", b"")
                if not length.isdigit():
                    await _refuse(send, 411, "Content-Length is required")
                    return
                if int(length) > self.ceiling:
                    await _refuse(send, 413, "The upload is too large")
                    return
        await self.app(scope, receive, send)


def upload_router(limits: CVSettings) -> APIRouter:
    router = APIRouter()

    @router.post(UPLOAD_PATH)
    async def upload(file: UploadFile = File(...)) -> dict[str, object]:  # noqa: B008
        data = await file.read(limits.max_bytes + 1)
        try:
            check_size(len(data), limits)
            valid = validate_cv(data, file.filename or "", limits)
        except CVValidationError as exc:
            status = _STATUS.get(type(exc), 422)
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        except ConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"status": "valid", "extension": valid.extension, "pages": valid.page_count}

    return router
