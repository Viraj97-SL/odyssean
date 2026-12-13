"""How the CLI obtains consent for the optional LLM stages (C89, FR-10).

The prompt shows the versioned consent wording (what is sent and what is not) and asks once. With
no terminal (a pipe, CI, cron) nobody can answer: the wording is printed to stderr and the guard
refuses, which `exit_on_domain_error` turns into exit code 3, as `privacy consent` does.
"""

from __future__ import annotations

import sys

import typer

from odyssean.privacy.consent import ConsentText
from odyssean.services import privacy as privacy_service
from odyssean.services.llm import LLMAccess


def _ask(text: ConsentText) -> bool:
    typer.echo(privacy_service.consent_prompt_text(text))
    return typer.confirm(privacy_service.consent_question(text), default=False)


def _show(text: ConsentText) -> None:
    typer.echo(privacy_service.consent_prompt_text(text), err=True)
    typer.echo(f"To allow it, run `odyssean privacy consent {text.provider}`.", err=True)


def cli_llm_access() -> LLMAccess:
    """Interactive only when stdin is a terminal; the wording is shown on every refusal."""
    return LLMAccess(prompt=_ask, interactive=sys.stdin.isatty(), on_refusal=_show)
