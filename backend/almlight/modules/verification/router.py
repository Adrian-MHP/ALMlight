from __future__ import annotations

import hashlib
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.core.errors import ValidationFailed
from almlight.modules.identity.models import User
from almlight.modules.items import service as items_svc
from almlight.modules.projects import marking
from almlight.modules.projects.access import get_project
from almlight.modules.verification import export, metrics, selection, service, templates
from almlight.modules.verification.schemas import FromTemplateIn, Key, PreviewIn, RemoveRecordsIn, SelectionIn

router = APIRouter(prefix="/projects/{project_key}", tags=["verification"])
MAX_JUNIT = 20 * 1024 * 1024
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class AddCasesIn(BaseModel):
    test_cases: list[Key] = Field(description="Test case keys or ids", max_length=1000)


class StepResultIn(BaseModel):
    result: str = Field(default="not_run", max_length=16)
    actual: str | None = Field(default=None, max_length=20_000)
    comment: str | None = Field(default=None, max_length=20_000)


class ResultIn(BaseModel):
    """Partial update: only the fields present in the request change (``null`` clears ``comment``, ``duration_ms``
    and ``defect``)."""

    result: str | None = Field(default=None, max_length=16,
                               description="Omit (or 'auto') to derive it from the step results")
    comment: str | None = Field(default=None, max_length=5000)
    duration_ms: int | None = Field(default=None, ge=0, le=2**31 - 1)
    defect: str | None = Field(default=None, max_length=40, description="Key of a problem report")
    step_results: list[StepResultIn] | None = Field(default=None, max_length=300)


class DefectIn(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=20_000)
    step: int | None = Field(default=None, ge=1, le=300, description="1-based number of the failed step")


def _records(db: Session, project, run) -> list[dict[str, Any]]:
    return service.records_view(db, project, run)


@router.get("/test-runs", summary="Test runs with their progress")
def list_runs(project_key: str, state: list[str] | None = Query(default=None), q: str | None = None,
              variant: str | None = None, template: str | None = Query(default=None, description="Template key"),
              limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
              user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    return metrics.runs_list(db, project, user, states=state, q=q, variant=variant, template=template, limit=limit,
                             offset=offset)


@router.get("/test-runs/{run_key}/summary", summary="Progress, results, defects, time and coverage of a run")
def run_summary(project_key: str, run_key: str, user: User = Depends(current_user),
                db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    return metrics.run_summary(db, project, service.require_run(db, project, run_key), viewer=user)


@router.get("/test-runs/{run_key}/records")
def list_records(project_key: str, run_key: str, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    project = get_project(db, project_key, user)
    return _records(db, project, service.require_run(db, project, run_key))


@router.post("/test-runs/{run_key}/records")
def add_records(project_key: str, run_key: str, body: AddCasesIn, user: User = Depends(current_user),
                db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """Add test cases by key (at their current version); equivalent to a ``keys`` selection."""
    project = get_project(db, project_key, user, "contributor")
    run = service.require_run(db, project, run_key)
    selection.apply(db, project, user, run, SelectionIn(source="keys", keys=body.test_cases))
    db.commit()
    return _records(db, project, run)


@router.post("/test-runs/{run_key}/selection", summary="Preview (dry run) or add a selection of test cases")
def select_cases(project_key: str, run_key: str, body: SelectionIn,
                 dry_run: bool = Query(default=True, description="true (default): preview only; false: add"),
                 user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Sources: ``keys``, ``document`` (live, or frozen on a ``baseline``), ``query``, or earlier runs (``run``: named
    ``runs``, or the runs of a ``release``, filtered by their latest result). A selection from a baseline pins every
    record to the baseline's version; ``pin`` freezes the current versions of any source."""
    project = get_project(db, project_key, user, "contributor")
    run = service.require_run(db, project, run_key)
    if dry_run:
        return selection.to_json(selection.resolve(db, project, run, body, user), dry_run=True)
    applied = selection.apply(db, project, user, run, body)
    db.commit()
    return {**selection.to_json(applied.resolved, dry_run=False, added=applied.added),
            "records": _records(db, project, run)}


@router.post("/test-runs/{run_key}/records/remove", summary="Remove test cases that have no result yet")
def remove_records(project_key: str, run_key: str, body: RemoveRecordsIn, user: User = Depends(current_user),
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    """Records with a result, step results or a defect are refused (``has_result``): they are evidence."""
    project = get_project(db, project_key, user, "contributor")
    run = service.require_run(db, project, run_key)
    removed, refused = service.remove_records(db, project, user, run, body.record_ids)
    db.commit()
    return {"removed": removed, "refused": refused, "records": _records(db, project, run)}


@router.patch("/test-runs/{run_key}/records/{record_id}")
def set_result(project_key: str, run_key: str, record_id: uuid.UUID, body: ResultIn,
               user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    project = get_project(db, project_key, user, "contributor")
    run = service.require_run(db, project, run_key)
    given = body.model_fields_set
    extra: dict[str, Any] = {}
    if "comment" in given:
        extra["comment"] = body.comment
    if "duration_ms" in given:
        extra["duration_ms"] = body.duration_ms
    if "defect" in given:
        extra["defect"] = items_svc.get_item(db, project, body.defect) if body.defect else None
    service.set_result(db, project, user, run, record_id, result=body.result, **extra,
                       step_results=[s.model_dump() for s in body.step_results] if body.step_results is not None
                       else None)
    db.commit()
    return _records(db, project, run)


@router.post("/test-runs/{run_key}/records/{record_id}/defect", status_code=201,
             summary="Create a problem report for a failed test and link it")
def raise_defect(project_key: str, run_key: str, record_id: uuid.UUID, body: DefectIn,
                 user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "contributor")
    run = service.require_run(db, project, run_key)
    defect = service.raise_defect(db, project, user, run, record_id, title=body.title, description=body.description,
                                  step=body.step)
    db.commit()
    return {"defect": defect.key, "records": _records(db, project, run)}


@router.post("/test-runs/from-template", status_code=201, summary="Create a test run from a run template")
def from_template(project_key: str, body: FromTemplateIn, user: User = Depends(current_user),
                  db: Session = Depends(get_db)) -> dict[str, Any]:
    """Copies the fields the template shares with a run, merges ``parameters`` by key (the request wins), applies the
    template's selection rule once and links the run to the template (``created_from``). Nothing is created if the
    rule cannot be applied."""
    project = get_project(db, project_key, user, "contributor")
    result = templates.instantiate(db, project, user, body)
    db.commit()
    return result


@router.post("/test-run-templates/{template_key}/preview", summary="What the template's selection rule selects now")
def preview_template(project_key: str, template_key: str, body: PreviewIn | None = None,
                     user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "contributor")
    templates.require_enabled(project)
    body = body or PreviewIn()
    return templates.preview(db, project, user, templates.get_template(db, project, template_key),
                             baseline=body.baseline, variant=body.variant)


@router.post("/test-runs/import-junit", summary="Create a test run from CI results (JUnit XML)")
def import_junit(project_key: str, file: UploadFile = File(...), title: str | None = Form(default=None),
                 environment: str | None = Form(default=None), build: str | None = Form(default=None),
                 variant: str | None = Form(default=None), user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "contributor")
    content = file.file.read(MAX_JUNIT + 1)
    if len(content) > MAX_JUNIT:
        raise ValidationFailed("JUnit file too large", {"reason": "file_too_large"})
    result = service.import_junit(db, project, user, content, title=title, environment=environment, build=build,
                                  variant=variant, source={"file": (file.filename or "")[:200],
                                                           "sha256": hashlib.sha256(content).hexdigest()})
    db.commit()
    return {"run": result["run"].key, "state": result["run"].state, "matched": result["matched"],
            "unmatched": result["unmatched"], "summary": result["summary"],
            "ambiguous": result["ambiguous"], "unmatched_total": result["unmatched_total"]}


def _export(db: Session, project_key: str, run_key: str, user: User, steps: bool, locale: str | None = None):
    """The project, the run, the export model and the information classification the file carries."""
    project = get_project(db, project_key, user)
    run = service.require_run(db, project, run_key)
    model = export.run_export_model(db, project, run, steps=steps, viewer=user)
    return project, run, model, export.marking_stamp(db, project, model, locale)


@router.get("/test-runs/{run_key}/export.xlsx", summary="Export a test run as an Excel workbook")
def export_xlsx(project_key: str, run_key: str, steps: bool = True, user: User = Depends(current_user),
                db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project, run, model, stamp = _export(db, project_key, run_key, user, steps, locale)
    return marking.deliver(db, project, user, export.export_xlsx(model, locale, stamp), f"{run.key}-results.xlsx",
                           XLSX, kind="test-run.xlsx", stamp=stamp, count=len(model["records"]))


@router.get("/test-runs/{run_key}/export.csv", summary="Export the records of a test run as CSV")
def export_csv(project_key: str, run_key: str, user: User = Depends(current_user),
               db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project, run, model, stamp = _export(db, project_key, run_key, user, False, locale)
    return marking.deliver(db, project, user, export.export_csv(model), f"{run.key}-results.csv",
                           "text/csv; charset=utf-8", kind="test-run.csv", stamp=stamp, count=len(model["records"]))


@router.get("/test-runs/{run_key}/export.json", summary="Export a test run as JSON (ariadne-test-run/1)")
def export_json(project_key: str, run_key: str, steps: bool = True, user: User = Depends(current_user),
                db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project, run, model, stamp = _export(db, project_key, run_key, user, steps, locale)
    return marking.deliver(db, project, user, export.export_json(model, stamp), f"{run.key}-results.json",
                           "application/json", kind="test-run.json", stamp=stamp, count=len(model["records"]))


@router.get("/test-runs/{run_key}/export-junit", summary="Export a test run as JUnit XML")
def export_junit(project_key: str, run_key: str, user: User = Depends(current_user),
                 db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user)
    run = service.require_run(db, project, run_key)
    cases = [tc.id for _, tc in service.records_of(db, run)] + [run.id]
    stamp = marking.effective(db, project, ids=cases, locale=locale)
    content = service.export_junit(db, project, run, stamp)
    return marking.deliver(db, project, user, content, f"{run.key}-junit.xml", "application/xml", kind="test-run.junit",
                           stamp=stamp, count=len(cases) - 1)


@router.get("/items/{item_key}/verification")
def item_verification(project_key: str, item_key: str, variant: str | None = None,
                      user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    item = items_svc.get_item(db, project, item_key)
    return service.verification_status(db, project, [item], variant, viewer=user)[item.id]


@router.get("/coverage")
def coverage(project_key: str, type: str, variant: str | None = None, user: User = Depends(current_user),
             db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    items_svc.item_type(project, type)
    return service.coverage(db, project, type, variant, viewer=user)


@router.get("/maturity", summary="Maturity per system element: specified / realised / verified / validated")
def maturity(project_key: str, type: str | None = None, variant: str | None = None,
             user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    project = get_project(db, project_key, user)
    return service.maturity(db, project, type, variant, viewer=user)


# Sub-routers (kept in their own files so they can be built independently); included last so the literal paths above
# keep their order.
from almlight.modules.verification import router_assign, router_ci, router_exchange, router_history  # noqa: E402

router.include_router(router_exchange.router)
router.include_router(router_ci.router)
router.include_router(router_history.router)
router.include_router(router_assign.router)
