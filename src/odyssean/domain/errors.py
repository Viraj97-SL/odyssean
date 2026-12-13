"""Typed errors (FR-3). Connectors raise these and never catch broad exceptions."""

from __future__ import annotations


class OdysseanError(Exception):
    """Root of all Odyssean domain errors."""


class ConnectorError(OdysseanError):
    """A connector could not complete a fetch; the run report records the type and source."""

    def __init__(self, message: str, *, source: str | None = None) -> None:
        self.source = source
        self.message = message
        super().__init__(f"[{source}] {message}" if source else message)


class SourceUnavailable(ConnectorError):
    """The source is down, erroring (for example HTTP 5xx) or unreachable."""

    def __init__(
        self, message: str, *, source: str | None = None, status_code: int | None = None
    ) -> None:
        super().__init__(message, source=source)
        self.status_code = status_code


class RateLimited(ConnectorError):
    """The source asked us to slow down (HTTP 429 or a quota)."""

    def __init__(
        self, message: str, *, source: str | None = None, retry_after: float | None = None
    ) -> None:
        super().__init__(message, source=source)
        self.retry_after = retry_after


class SourceDeadlineExceeded(ConnectorError):
    """One source did not finish within its per-run time budget and was cut off.

    Raised by the runner, never by a connector: it bounds the total time a source may spend
    (requests, retries and the rate limiter's own waiting), so one slow source cannot stall a run.
    """


class PolicyViolation(ConnectorError):
    """The fetch would breach a source policy (robots.txt, undeclared host, disabled tier)."""


class ParseError(ConnectorError):
    """The source responded but the payload could not be parsed into postings."""


class ResponseTooLarge(ParseError):
    """One response exceeded the body size cap.

    A `ParseError`, kept apart so a connector that fetches many independent resources (one
    employer board each) can skip the oversize one and mark the fetch incomplete instead of
    failing the whole source.
    """


class RegistrationError(OdysseanError):
    """A connector or policy was refused by the registry (invalid policy, avoid tier, duplicate)."""


class UnknownSource(OdysseanError):
    """No source with this id is registered."""


class BoardNotFound(SourceUnavailable):
    """One employer's public board answered 404 (wrong slug, or the board was taken down).

    A `SourceUnavailable` with status 404, kept apart so a connector can skip that employer and
    mark the fetch incomplete instead of failing the whole source.
    """

    def __init__(self, message: str, *, source: str | None = None) -> None:
        super().__init__(message, source=source, status_code=404)


class ConfigurationError(OdysseanError):
    """The configuration cannot be used as given (for example a missing optional driver)."""


class CVParseError(OdysseanError):
    """A CV file could not be parsed in the sandbox (crash, bad output, unknown job)."""


class CVParseTimeout(CVParseError):
    """The sandboxed parser exceeded its wall-time limit and was killed (FR-1, T-24)."""


class CVValidationError(OdysseanError):
    """A CV file was refused before any parser saw it (FR-1). Subclasses name the reason."""


class CVUnsupportedType(CVValidationError):
    """The extension is not .pdf or .docx."""


class CVBadMagic(CVValidationError):
    """The file's leading bytes do not match its extension, or the container is unreadable."""


class CVTooLarge(CVValidationError):
    """The file exceeds `cv.max_bytes`."""


class CVTooManyPages(CVValidationError):
    """The PDF exceeds `cv.max_pages`."""


class CVActiveContent(CVValidationError):
    """The file carries active content (scripts, macros, embedded objects) and is refused."""


class DoclingUnavailable(CVParseError):
    """python-docx could not read the file and the Docling environment is not installed."""


class NoExtractableText(CVParseError):
    """The file has no text layer (an image-only scan); OCR is out of scope (FR-2)."""


class ProfileNotFound(OdysseanError):
    """No stored profile (or no such item in it) for the requested CV."""


class ProfileEditConflict(OdysseanError):
    """A re-parse would replace user edits; it needs `confirm_overwrite` (FR-6)."""


class MatchRunAborted(OdysseanError):
    """The CV a match run was reading was deleted while it ran; the run stops (FR-7)."""
