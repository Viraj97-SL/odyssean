"""Provider catalogue and consent wording (C89, FR-10, T-35).

One entry per provider a CV-derived call can reach: Gemini, any OpenAI-compatible endpoint, and
`local` (an OpenAI-compatible endpoint on a loopback host that the user declared local). Each
entry carries its own consent-text version and the exact "what is sent" and "what is not sent"
lines, so the CLI prompt and the UI modal show the same words. Changing any wording means
bumping `consent_version`, which makes `ConsentGuard` ask again (AC-10).
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

ProviderKind = Literal["cloud", "local"]

_CLOUD_SENT: Final = (
    "CV text after redaction: placeholders replace your name, email, phone, address, "
    "postcode and profile links, and referee sections are removed.",
    "Skills, roles, employers and dates as they appear in that redacted text.",
)
_CLOUD_NOT_SENT: Final = (
    "Your name, email, phone number, address and profile links (never sent).",
    "Your CV file, referee details and your user facts such as right to work or notice period.",
    "Your match history, saved lists and any other data held in your local stores.",
)


class UnknownProviderError(Exception):
    """The provider id is not in the catalogue, so there is no consent text for it."""


class ProviderEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    display_name: str
    kind: ProviderKind
    consent_version: str = Field(min_length=1)
    sent: tuple[str, ...]
    not_sent: tuple[str, ...]
    retention_note: str


CATALOGUE: dict[str, ProviderEntry] = {
    "gemini": ProviderEntry(
        id="gemini",
        display_name="Google Gemini",
        kind="cloud",
        consent_version="1",
        sent=_CLOUD_SENT,
        not_sent=_CLOUD_NOT_SENT,
        retention_note=(
            "Google may log or retain what it receives under its own terms; check them for "
            "your account type before you agree."
        ),
    ),
    "openai": ProviderEntry(
        id="openai",
        display_name="an OpenAI-compatible provider",
        kind="cloud",
        consent_version="1",
        sent=_CLOUD_SENT,
        not_sent=_CLOUD_NOT_SENT,
        retention_note=(
            "The service behind your configured base_url may log or retain what it receives "
            "under its own terms; check them before you agree."
        ),
    ),
    "local": ProviderEntry(
        id="local",
        display_name="a model on this machine",
        kind="local",
        consent_version="1",
        sent=("CV-derived text goes only to a loopback endpoint you declared local.",),
        not_sent=(
            "Nothing leaves this machine, so no redacted copy is made for an outside service.",
            "User facts (right to work, notice period) are still never put in a prompt.",
        ),
        retention_note="Retention depends on the local model server you run.",
    ),
}
PROVIDER_IDS: Final = tuple(CATALOGUE)


def provider_entry(provider: str) -> ProviderEntry:
    """The catalogue entry for `provider`; raise `UnknownProviderError` if there is none."""
    try:
        return CATALOGUE[provider]
    except KeyError:
        raise UnknownProviderError(f"no consent text for provider {provider!r}") from None


def render_body(entry: ProviderEntry) -> str:
    """The full consent wording, shared by the CLI prompt and the UI modal."""
    sent = "\n".join(f"  - {line}" for line in entry.sent)
    not_sent = "\n".join(f"  - {line}" for line in entry.not_sent)
    return (
        f"Redacted CV text may be sent to {entry.display_name} ({entry.id}), "
        f"consent text version {entry.consent_version}.\n"
        f"What is sent:\n{sent}\nWhat is not sent:\n{not_sent}\n{entry.retention_note}"
    )
