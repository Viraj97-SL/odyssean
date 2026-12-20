"""Matches page: ranked list with filters, run, dismiss and save (FR-30, FR-10, C77)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.exc import OperationalError

from odyssean.domain.errors import ConfigurationError
from odyssean.domain.job import RoleFamily
from odyssean.domain.role_scope import (
    RoleScope,
    families_in_scope,
    family_in_scope,
    offered_family,
    role_family_label,
)
from odyssean.match.results import Mark
from odyssean.services import match as match_service
from odyssean.ui.routes.common import app_settings, redirect, render

router = APIRouter()
MATCHES: Final = "/matches"
View = Literal["active", "saved", "dismissed"]
NO_JOBS_DB: Final = (
    "the jobs database has no jobs table yet; run `odyssean db init` and ingest first"
)


@contextmanager
def jobs_db_guard() -> Iterator[None]:
    """A missing jobs table is a setup problem, not a crash."""
    try:
        yield
    except OperationalError as exc:
        raise ConfigurationError(NO_JOBS_DB) from exc


def _matches_query(entry: match_service.ListedMatch, needle: str) -> bool:
    haystack = entry.match.job_id
    if entry.job is not None:
        haystack = f"{entry.job.title} {entry.job.company_name} {haystack}"
    return needle in haystack.casefold()


def _visible(
    entries: list[match_service.ListedMatch], view: View, query: str
) -> list[match_service.ListedMatch]:
    needle = query.strip().casefold()
    chosen = [e for e in entries if view != "dismissed" or e.match.mark == "dismissed"]
    return [e for e in chosen if _matches_query(e, needle)] if needle else chosen


def _in_family(
    entries: list[match_service.ListedMatch], family: RoleFamily | None, scope: RoleScope
) -> list[match_service.ListedMatch]:
    """The role filter (SPEC-006 FR-22): a posting's family is read as the scope reads it."""
    if family is None:
        return entries
    return [
        e
        for e in entries
        if e.job is not None and family_in_scope(e.job.role_family, scope) is family
    ]


@router.get(MATCHES, response_class=HTMLResponse)
def matches_page(
    request: Request, view: View = "active", q: str = "", family: str = ""
) -> HTMLResponse:
    settings = app_settings(request)
    scope = settings.role_scope
    chosen = offered_family(family, scope) if family else None
    with jobs_db_guard():
        listing = match_service.list_matches(
            settings, saved_only=view == "saved", include_dismissed=view == "dismissed"
        )
    entries = _in_family(_visible(listing.entries, view, q), chosen, scope)
    reasons = listing.entries[0].match.detail.get("degraded_reasons", []) if listing.entries else []
    return render(
        request,
        "matches.html",
        active="matches",
        listing=listing,
        entries=entries,
        reasons=reasons,
        view=view,
        query=q,
        family=chosen.value if chosen else "",
        families=[(f.value, role_family_label(f)) for f in families_in_scope(scope)],
        corpus=match_service.corpus_status(settings),
    )


@router.post("/matches/run")
async def run_matches(request: Request) -> RedirectResponse:
    settings = app_settings(request)
    with jobs_db_guard():
        await run_in_threadpool(match_service.run_matching, settings)
    return redirect(MATCHES, "match_done")


@router.post("/matches/mark")
def mark_match(
    request: Request,
    job_id: Annotated[str, Form()],
    mark: Annotated[Literal["dismissed", "saved", "clear"], Form()],
    back: Annotated[str, Form()] = MATCHES,
) -> RedirectResponse:
    chosen: Mark | None = None if mark == "clear" else mark
    match_service.mark_job(app_settings(request), job_id, chosen)
    target = back if back.startswith("/") and not back.startswith("//") else MATCHES
    return redirect(target, f"marked_{mark}")
