"""`odyssean apply signin`: save, check or forget your own sign-in for a site (SPEC-006 FR-14).

The sign-in goes to the OS keyring only. It is read from a hidden prompt, never from an option
or an environment variable (those end up in shell history and process lists), and never printed.
"""

from __future__ import annotations

from typing import Annotated

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code)


def signin(
    host: Annotated[str, typer.Argument(help="The site's host, for example jobs.lever.co.")],
    forget: Annotated[bool, typer.Option("--forget", help="Remove the saved sign-in.")] = False,
    check: Annotated[
        bool, typer.Option("--check", help="Say whether a sign-in is saved; shows no value.")
    ] = False,
) -> None:
    """Save your own sign-in for an allowlisted site in the OS keyring; you press the button."""
    from pydantic import SecretStr

    from odyssean.apply.allowlist import Allowlist
    from odyssean.apply.credential_keyring import KeyringCredentialStore
    from odyssean.apply.credentials import CredentialError, SiteCredential, storable_host
    from odyssean.apply.settings import load_apply_settings

    store = KeyringCredentialStore()
    try:
        cleaned = storable_host(host)
        if forget:
            store.delete(cleaned)
            typer.echo(f"no sign-in is saved for {cleaned} now.")
            return
        if check:
            saved = store.get(cleaned) is not None
            typer.echo(f"{cleaned}: {'a sign-in is saved' if saved else 'no sign-in saved'}")
            return
        if not Allowlist(load_apply_settings().allowlist).permits(f"https://{cleaned}/"):
            raise _fail(
                f"{cleaned} is not on the apply allowlist; a sign-in is only used on those hosts",
                EXIT_POLICY_REFUSAL,
            )
        username = typer.prompt(f"Username or email for {cleaned}")
        password = typer.prompt("Password", hide_input=True)
        store.put(
            cleaned, SiteCredential(username=SecretStr(username), password=SecretStr(password))
        )
    except CredentialError as error:
        raise _fail(str(error), EXIT_HARD_FAILURE) from error
    typer.echo(f"sign-in saved for {cleaned} in the OS keyring.")
