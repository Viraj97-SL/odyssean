"""Typed email input and send result (FR-41). Templates (T65) will produce `OutgoingEmail`."""

from __future__ import annotations

import re
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_ADDRESS: Final = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")
_SAFE_FILENAME: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
MAX_ATTACHMENT_BYTES: Final = 5_000_000
MAX_RECIPIENTS: Final = 50


def mask_address(address: str) -> str:
    """Reduce an address to a hint for logs and reports: `r***@e***.org`."""
    local, sep, domain = address.partition("@")
    if not sep or not local or "." not in domain:
        return "***"
    host, _, tld = domain.rpartition(".")
    return f"{local[0]}***@{host[:1]}***.{tld}"


class Attachment(BaseModel):
    """A PNG chart attached to the email."""

    model_config = ConfigDict(frozen=True)

    filename: str
    content: bytes = Field(repr=False)

    @field_validator("filename")
    @classmethod
    def _check_filename(cls, value: str) -> str:
        if not _SAFE_FILENAME.match(value):
            raise ValueError("attachment filename must be a plain file name")
        return value

    @field_validator("content")
    @classmethod
    def _check_content(cls, value: bytes) -> bytes:
        if not value or len(value) > MAX_ATTACHMENT_BYTES:
            raise ValueError("attachment must be non-empty and under the size limit")
        return value


class OutgoingEmail(BaseModel):
    """Everything a transport needs; header values are validated against injection."""

    model_config = ConfigDict(frozen=True)

    subject: str = Field(min_length=1, max_length=200)
    html: str
    text: str
    attachments: list[Attachment] = Field(default_factory=list)
    recipients: list[str] = Field(min_length=1, max_length=MAX_RECIPIENTS)

    @field_validator("subject")
    @classmethod
    def _single_line(cls, value: str) -> str:
        if "\r" in value or "\n" in value:
            raise ValueError("subject must be a single line")
        return value

    @field_validator("recipients")
    @classmethod
    def _valid_addresses(cls, value: list[str]) -> list[str]:
        if any(not _ADDRESS.match(address) for address in value):
            raise ValueError("a recipient is not a valid address")
        return value


class SendResult(BaseModel):
    """What happened, for the run report. Holds masked recipients only, never secrets."""

    model_config = ConfigDict(frozen=True)

    status: Literal["dry_run", "sent", "failed"]
    transport: Literal["smtp", "resend"]
    recipients_masked: list[str]
    recipient_count: int
    attachment_count: int
    message_id: str | None = None
    error: str | None = None
