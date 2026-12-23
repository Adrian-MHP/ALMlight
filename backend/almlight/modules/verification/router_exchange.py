"""Verification exchange endpoints: offline results round trip, test-case exchange with steps, PDF run report.

Included by `router.py`; its routes share the verification router's prefix and tag.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from almlight.core import i18n
from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.core.schemas import form_flag
from almlight.modules.collab.router import flush_project
from almlight.modules.identity.models import User
from almlight.modules.io import xlsx_safe
from almlight.modules.items import service as items_svc
from almlight.modules.items.lifecycle import ensure_editable
from almlight.modules.projects import marking
from almlight.modules.projects.access import get_project
from almlight.modules.verification import case_exchange, offline, report_pdf, service
from almlight.modules.verification.limits import MAX_FILE

router = APIRouter(tags=["verification"])  # the verification router adds the project prefix
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DRY_RUN = "true (default): preview only; false: apply"


def _read_upload(file: UploadFile) -> bytes:
    content = file.file.read(MAX_FILE + 1)
    if len(content) > MAX_FILE:
        raise xlsx_safe.refuse("file_too_large", f"The file is larger than {MAX_FILE // (1024 * 1024)} MB")
    return content


# --- offline execution ----------------------------------------------------------------------------------------------


@router.post("/test-runs/{run_key}/import-results",
             summary="Import the results of an exported, filled-in run file (dry run by default)")
def import_results(
    project_key: str, run_key: str, file: UploadFile = File(...),
    dry_run_raw: str | None = Form(default=None, alias="dry_run", description=DRY_RUN),
    overwrite_raw: str | None = Form(default=None, alias="overwrite",
                                     description="true: also apply rows whose result changed meanwhile"),
    skip_invalid_raw: str | None = Form(default=None, alias="skip_invalid",
                                        description="true: apply the valid rows although others have errors"),
    user: User = Depends(current_user), db: Session = Depends(get_db), locale: str = Depends(ui_locale),
) -> dict[str, Any]:
    """The file is the run's Excel / CSV / JSON export with ``result``, ``comment``, ``duration_s``, ``defect`` and
    the step results filled in. Rows are matched by test case key. Per field the file, the state at export time (origin
    hashes) and the database are compared: what the tester changed is applied, what somebody else changed meanwhile is
    a ``conflict`` and stays untouched unless ``overwrite`` is set. Errors block the whole import unless
    ``skip_invalid`` is set. The importing user is the executor of every record written."""
    dry_run = form_flag(dry_run_raw, True)
    overwrite = form_flag(overwrite_raw, False)
    skip_invalid = form_flag(skip_invalid_raw, False)
    project = get_project(db, project_key, user, "contributor")
    run = service.require_run(db, project, run_key)
    items_svc.lock_item(db, run)  # lock first, then check: a concurrent "complete" or result is seen
    ensure_editable(project, run)  # a completed or aborted run is frozen, also for a preview
    content = _read_upload(file)
    filename = file.filename or "results"
    parsed = offline.parse_file(filename, content)
    verified = offline.check_identity(project, run, parsed)
    plan = offline.plan(db, project, run, parsed, overwrite=overwrite)
    blocked = plan.counts["error"] > 0 and not skip_invalid
    if dry_run or blocked:
        db.commit()
        return offline.to_json(plan, dry_run=dry_run, applied=False, blocked=blocked, run=run, locale=locale,
                               parsed_identity_checked=verified)
    written = offline.apply(db, project, user, run, plan, filename=filename, sha256=offline.file_sha256(content),
                            skip_invalid=skip_invalid)
    out = offline.to_json(plan, dry_run=False, applied=True, blocked=False, run=run, locale=locale,
                          parsed_identity_checked=verified)
    out["applied_count"] = written
    out["records"] = service.records_view(db, project, run)
    db.commit()
    return out


@router.get("/test-runs/{run_key}/export.pdf", summary="Test report of a run as PDF")
def export_pdf(project_key: str, run_key: str,
               steps: str = Query(default="failed", pattern="^(failed|all|none)$",
                                  description="Step detail: of failed and blocked tests only, of all, or none"),
               user: User = Depends(current_user), db: Session = Depends(get_db),
               locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user)
    run = service.require_run(db, project, run_key)
    content, stamp, count = report_pdf.render_run_report_marked(db, project, run, steps=steps, locale=locale, user=user)
    return marking.deliver(db, project, user, content, f"{run.key}-report.pdf", "application/pdf",
                           kind="test-run.pdf", stamp=stamp, count=count)


# --- test-case exchange ---------------------------------------------------------------------------------------------


def _cases(db: Session, project: Any, user: User, document: str | None, keys: list[str] | None,
           type_: list[str] | None, q: str | None, state: list[str] | None, ql: str | None, cond: str | None,
           include_obsolete: bool) -> list[Any]:
    return case_exchange.select_cases(db, project, user, document=document, keys=keys, types=type_, q=q, ql=ql,
                                      cond=cond, states=state, include_obsolete=include_obsolete)


@router.get("/test-cases/export.xlsx", summary="Test cases with their steps as an Excel workbook (one row per step)")
def export_cases_xlsx(project_key: str, document: str | None = None, keys: list[str] | None = Query(default=None),
                      type: list[str] | None = Query(default=None), q: str | None = None,
                      state: list[str] | None = Query(default=None), ql: str | None = None, cond: str | None = None,
                      include_obsolete: bool = False, user: User = Depends(current_user),
                      db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user)
    items = _cases(db, project, user, document, keys, type, q, state, ql, cond, include_obsolete)
    stamp = marking.effective(db, project, ids=[i.id for i in items], locale=locale)
    return marking.deliver(db, project, user, case_exchange.export_xlsx(db, project, items, viewer=user, marking=stamp),
                           f"{project.key}-test-cases.xlsx", XLSX, kind="test-cases.xlsx", stamp=stamp,
                           count=len(items))


@router.get("/test-cases/export.csv", summary="Test cases with their steps as CSV (one row per step)")
def export_cases_csv(project_key: str, document: str | None = None, keys: list[str] | None = Query(default=None),
                     type: list[str] | None = Query(default=None), q: str | None = None,
                     state: list[str] | None = Query(default=None), ql: str | None = None, cond: str | None = None,
                     include_obsolete: bool = False, user: User = Depends(current_user),
                     db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user)
    items = _cases(db, project, user, document, keys, type, q, state, ql, cond, include_obsolete)
    stamp = marking.effective(db, project, ids=[i.id for i in items], locale=locale)
    return marking.deliver(db, project, user, case_exchange.export_csv(db, project, items, viewer=user),
                           f"{project.key}-test-cases.csv", "text/csv; charset=utf-8", kind="test-cases.csv",
                           stamp=stamp, count=len(items))


@router.get("/test-cases/export.json", summary="Test cases with their steps as JSON (ariadne-test-cases/1)")
def export_cases_json(project_key: str, document: str | None = None, keys: list[str] | None = Query(default=None),
                      type: list[str] | None = Query(default=None), q: str | None = None,
                      state: list[str] | None = Query(default=None), ql: str | None = None, cond: str | None = None,
                      include_obsolete: bool = False, user: User = Depends(current_user),
                      db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user)
    items = _cases(db, project, user, document, keys, type, q, state, ql, cond, include_obsolete)
    stamp = marking.effective(db, project, ids=[i.id for i in items], locale=locale)
    return marking.deliver(db, project, user, case_exchange.export_json(db, project, items, viewer=user,
                                                                        marking=stamp),
                           f"{project.key}-test-cases.json", "application/json", kind="test-cases.json", stamp=stamp,
                           count=len(items))


@router.post("/test-cases/import", summary="Import test cases with their steps (dry run by default)")
def import_cases(
    project_key: str, file: UploadFile = File(...),
    dry_run_raw: str | None = Form(default=None, alias="dry_run", description=DRY_RUN),
    default_type: str | None = Form(default=None, description="Item type of new cases (a test case type)"),
    default_parent: str | None = Form(default=None, description="Key of the document or heading that new cases go to"),
    user: User = Depends(current_user), db: Session = Depends(get_db), locale: str = Depends(ui_locale),
) -> dict[str, Any]:
    """Rows with the key of an existing test case update it (including its steps), rows without a key (or with an
    unknown one) create a test case. Everything is applied in one transaction or nothing is; a case that is frozen or
    under change control is a row error."""
    dry_run = form_flag(dry_run_raw, True)
    project = get_project(db, project_key, user, "contributor")
    parent = default_parent.strip() if default_parent and default_parent.strip() else None
    if parent:
        parent = items_svc.get_item(db, project, parent).key  # a project's own item, or 404
    content = _read_upload(file)
    if not dry_run:
        flush_project(project.id)
    result = case_exchange.import_cases(db, project, user, file.filename or "test-cases", content,
                                        default_type=default_type or None, default_parent=parent, dry_run=dry_run)
    db.commit()
    for r in result["results"]:
        if r.get("error"):
            r["error"] = i18n.tr(r["error"], locale)
    return result
