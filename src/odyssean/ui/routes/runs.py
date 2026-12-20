"""Supervisor-run pages: start a run, list runs, read one run's whiteboard (SPEC-006 FR-10, FR-19).

Each handler calls the same `odyssean.services.apply_run` function as `odyssean apply run`,
`apply runs` and `apply run-show`, behind the same gate as the other apply pages (feature flag,
then the notice). A run only plans: nothing here opens a browser or sends an application.
Whiteboard payloads and task details can carry text taken from job postings, so the templates
print them through Jinja's autoescape and never mark anything safe.
"""

from __future__ import annotations

import json
import re
from typing import Any, Final

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from odyssean.ui.routes.approvals import (
    SettingsLoader,
    UiError,
    _page,
    _reader_environment,
    _session,
)

PREFIX: Final = "/apply/runs"
TIER_LOWEST: Final = 1
TIER_HIGHEST: Final = 3
TIER_LABELS: Final = ((1, "1: scripts only"), (2, "2: scripts, then LLM"), (3, "3: all tiers"))
_SEPARATORS: Final = re.compile(r"[\s,]+")
_STATUS_NOT_FOUND: Final = 404
_SEE_OTHER: Final = 303
_ACTIVE: Final = "approvals"  # the navigation entry these pages belong to


def _split(job_ids: str) -> list[str]:
    return [part for part in _SEPARATORS.split(job_ids) if part]


def _timeline(entries: Any) -> list[dict[str, Any]]:
    return [
        {
            "seq": e.seq,
            "at": e.at.isoformat(timespec="seconds"),
            "author": e.author,
            "kind": e.kind.value,
            "payload": json.dumps(e.payload, sort_keys=True, default=str),
        }
        for e in entries
    ]


def runs_router(load_settings: SettingsLoader) -> APIRouter:
    router = APIRouter(prefix=PREFIX)

    @router.get("", response_class=HTMLResponse)
    def list_runs(request: Request) -> HTMLResponse:
        with _session(load_settings) as ctx:
            from odyssean.services import apply_run

            runs = apply_run.list_runs(ctx)
        context = {"runs": runs, "tiers": TIER_LABELS, "default_tier": TIER_HIGHEST}
        return _page(request, "apply_runs.html", {**context, "active": _ACTIVE})

    @router.post("")
    async def start_run(
        job_ids: str = Form(...),
        max_tier: int = Form(TIER_HIGHEST, ge=TIER_LOWEST, le=TIER_HIGHEST),
    ) -> Response:
        with _session(load_settings, _reader_environment) as ctx:
            from odyssean.orchestrator.models import Tier
            from odyssean.services import apply_run

            report = await apply_run.run_jobs(ctx, _split(job_ids), max_tier=Tier(max_tier))
        return RedirectResponse(f"{PREFIX}/{report.run_id}", status_code=_SEE_OTHER)

    @router.get("/{run_id}", response_class=HTMLResponse)
    def show_run(request: Request, run_id: str) -> HTMLResponse:
        with _session(load_settings) as ctx:
            from odyssean.services import apply_run

            try:
                stored = apply_run.get_run(ctx, run_id)
            except apply_run.RunNotFoundError as error:
                raise UiError(_STATUS_NOT_FOUND, str(error)) from error
        context = {"run": stored.run, "tasks": stored.tasks, "timeline": _timeline(stored.entries)}
        return _page(request, "apply_run.html", {**context, "active": _ACTIVE})

    return router
