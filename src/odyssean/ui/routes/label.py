"""The labelling page (SPEC-005 FR-4, FR-5, NFR-12). A thin wrapper over `odyssean.evals.service`.

The routes exist only while `features.labelling` is on (else 404). The page shows an item's text
and the allowed values and nothing the system believes about it. No control is pre-selected; a
save without a choice is a 422 and saves nothing. The CLI (`eval label show|set|status`) calls the
same service functions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

from odyssean.domain.errors import OdysseanError
from odyssean.evals import service
from odyssean.evals.labels import SET_NAMES, LabelRejectedError
from odyssean.evals.rubric import DEFAULT_RUBRIC
from odyssean.evals.sample_file import SampleMissingError
from odyssean.ui.routes.common import app_settings, redirect, render

LABEL: Final = "/label"
UNPROCESSABLE: Final = 422
_SIMPLE_FIELDS: Final = ("role_family", "seniority", "duplicate")


def _require_flag(request: Request) -> None:
    if not app_settings(request).features.labelling:
        raise HTTPException(status_code=404)


router = APIRouter(dependencies=[Depends(_require_flag)])


def _known_set(set_name: str) -> str:
    if set_name not in SET_NAMES:
        raise HTTPException(status_code=404)
    return set_name


def _rubric(request: Request) -> Path:
    path: Path = getattr(request.app.state, "label_rubric", DEFAULT_RUBRIC)
    return path


def _salary(form: Any) -> dict[str, Any] | None:
    mode = str(form.get("salary_mode") or "")
    if mode == "not_stated":
        return {"stated": False}
    if mode != "stated":
        return None
    keys = {"min": "salary_min", "max": "salary_max", "currency": "salary_currency",
            "period": "salary_period"}  # fmt: skip
    values = {name: (str(form.get(field) or "").strip() or None) for name, field in keys.items()}
    return {"stated": True, **values}


def _choices(form: Any) -> dict[str, Any]:
    typed: dict[str, Any] = {
        name: str(form[name]) for name in _SIMPLE_FIELDS if str(form.get(name) or "")
    }
    grade = str(form.get("grade") or "")
    if grade:
        typed["grade"] = int(grade) if grade.isdigit() else grade
    pay = _salary(form)
    if pay is not None:
        typed["salary"] = pay
    return typed


@router.get(LABEL, response_class=HTMLResponse)
def label_index(request: Request) -> HTMLResponse:
    rows = []
    for name in SET_NAMES:
        try:
            rows.append(service.status(app_settings(request).data_dir, name))
        except SampleMissingError:
            continue
    return render(request, "label_index.html", active="label", rows=rows)


def _page(request: Request, set_name: str, *, status: int = 200, error: str | None = None) -> Any:
    view = service.show_item(app_settings(request).data_dir, set_name)
    return render(
        request,
        "label.html",
        status=status,
        active="label",
        set_name=set_name,
        view=view,
        error=error,
    )


@router.get(LABEL + "/{set_name}", response_class=HTMLResponse)
def label_page(request: Request, set_name: str) -> Any:
    _known_set(set_name)
    try:
        return _page(request, set_name)
    except SampleMissingError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(LABEL + "/{set_name}")
async def label_save(request: Request, set_name: str) -> Any:
    _known_set(set_name)
    form = await request.form()
    item_id = str(form.get("item_id") or "")
    skip = str(form.get("action") or "") == "skip"
    try:
        service.save_label(
            app_settings(request).data_dir,
            set_name,
            item_id,
            None if skip else _choices(form),
            skip=skip,
            rubric=_rubric(request),
        )
    except (LabelRejectedError, OdysseanError) as exc:
        return _page(request, set_name, status=UNPROCESSABLE, error=str(exc))
    return redirect(f"{LABEL}/{set_name}")
