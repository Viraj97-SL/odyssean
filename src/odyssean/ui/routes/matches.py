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


@router.get(MATCHES, response_class=HTMLResponse)
def matches_page(request: Request, view: View = "active", q: str = "") -> HTMLResponse:
    settings = app_settings(request)
    with jobs_db_guard():
        listing = match_service.list_matches(
            settings, saved_only=view == "saved", include_dismissed=view == "dismissed"
        )
    entries = _visible(listing.entries, view, q)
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
