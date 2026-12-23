"""ERP handover endpoints (docs/17, docs/09): preview and export of material masters, BOM and routing as files with a
column mapping, and the ERP's material numbers back.

Permissions follow the other connector exports: the export and its preview are open to every member of the project
(what leaves is what a member can read, and only released items by default); the numbers import needs the contributor
role. A non-member gets 404 like everywhere else.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.core.errors import ValidationFailed
from almlight.core.i18n import tr
from almlight.core.schemas import form_flag
from almlight.modules.audit import service as audit
from almlight.modules.baselines.models import Baseline
from almlight.modules.bom.views import resolve_view, views_out
from almlight.modules.connectors import erp
from almlight.modules.identity.models import User
from almlight.modules.items import service as items_svc
from almlight.modules.projects import marking
from almlight.modules.projects.access import get_project

router = APIRouter(prefix="/projects/{project_key}/connectors/erp", tags=["connectors"])
MAX_NUMBERS_FILE = 20 * 1024 * 1024
DRY_RUN = "true (default): preview only; false: apply"


class ErpExportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str = Field(min_length=1, max_length=64, description="Key of the item the structure starts at")
    view: str | None = Field(default=None, max_length=64, description="Structure view; default: the first one")
    preset: Literal["generic", "sap_like"] = "generic"
    mapping: dict[str, Any] = Field(default_factory=dict, description="Column overrides per file: "
                                    "{materials|bom|routing: [{id, target?, source?, omit?}]}")
    only_released: bool = True
    since_baseline: str | None = Field(default=None, max_length=200, description="Baseline id or name: a delta")
    format: Literal["zip", "xlsx"] = "zip"
    decimal: Literal["point", "comma"] = "point"
    effective: date | None = None


def _handover(db: Session, project: Any, user: User, body: ErpExportIn) -> tuple[erp.Handover, Any]:
    root = items_svc.get_item(db, project, body.root)
    view = resolve_view(project, body.view)
    handover = erp.build(db, project, user, root, view=view, preset=body.preset, mapping=body.mapping,
                         only_released=body.only_released, since_baseline=body.since_baseline,
                         effective=body.effective)
    return handover, root


@router.get("/options", summary="Presets, valid column sources, views, routing binding and baselines for the handover")
def options(project_key: str, view: str | None = None, user: User = Depends(current_user),
            db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    chosen = resolve_view(project, view)
    baselines = db.execute(select(Baseline).where(Baseline.project_id == project.id)
                           .order_by(Baseline.created_at.desc())).scalars().all()
    return {"views": views_out(project), "view": chosen.key, "presets": erp.preset_listing(project, chosen),
            "preset_note": erp.PRESET_NOTE, "sources": erp.source_help(project, chosen),
            "routing": erp.routing_bound(project),
            "baselines": [{"id": str(b.id), "name": b.name, "scope": b.scope_root_id is not None} for b in baselines]}


@router.post("/preview", summary="What an export would contain: counts, delta, unreleased items, columns, first rows")
def preview(project_key: str, body: ErpExportIn, user: User = Depends(current_user), db: Session = Depends(get_db),
            locale: str = Depends(ui_locale)) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    handover, _ = _handover(db, project, user, body)
    out = erp.preview(handover, body.decimal)
    out["routing"] = tr(out["routing"], locale)
    out["warnings"] = [tr(w, locale) for w in out["warnings"]]
    out["omitted_columns"] = [{**o, "reason": tr(o["reason"], locale)} for o in out["omitted_columns"]]
    return out


@router.post("/export", summary="Material masters, BOM and routing as a zip of CSV files (or one workbook) with a "
                                "manifest")
def export(project_key: str, body: ErpExportIn, user: User = Depends(current_user),
           db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user)
    handover, root = _handover(db, project, user, body)
    stamp = marking.effective(db, project, values=handover.marking_values, locale=locale)
    content, media, manifest = erp.package(handover, body.format, body.decimal, stamp)
    counts = manifest["counts"]
    audit.record(db, actor=user, action="connector.exported", entity_type="project", entity_id=project.id,
                 project_id=project.id, related_ids=[root.id],
                 summary=f"ERP handover of {root.key}: {counts['materials']} materials, {counts['bom_lines']} BOM "
                         f"lines, {counts['routing_operations']} operations",
                 details={"system": "erp", "root": root.key, "view": manifest["view"], "preset": body.preset,
                          "format": body.format, "counts": counts, "baseline": manifest["baseline"],
                          "only_released": body.only_released, "unreleased": len(handover.unreleased),
                          "files": manifest["files"]})
    name = f"{project.key}-{root.key}-erp-{manifest['view']}" + ("-delta" if manifest["baseline"] else "")
    ext = "xlsx" if body.format == "xlsx" else "zip"
    db.commit()
    return marking.deliver(db, project, user, content, f"{name}.{ext}", media, kind="erp-handover", stamp=stamp,
                           count=counts["materials"], extra={"X-Ariadne-Counts": json.dumps(counts)},
                           related_ids=[root.id])


@router.post("/numbers", summary="ERP material numbers back (CSV/XLSX with key and erp_number); dry run by default")
def numbers(project_key: str, file: UploadFile = File(...),
            dry_run_raw: str | None = Form(default=None, alias="dry_run", description=DRY_RUN),
            user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    dry_run = form_flag(dry_run_raw, True)
    project = get_project(db, project_key, user, "contributor")
    content = file.file.read(MAX_NUMBERS_FILE + 1)
    if len(content) > MAX_NUMBERS_FILE:
        raise ValidationFailed("File too large")
    if not content:
        raise ValidationFailed("The file is empty")
    records = erp.read_numbers_file(file.filename or "numbers.csv", content)
    if not dry_run:
        erp.lock_numbers(db, project)  # plan and apply of two imports never overlap: no number goes to two items
    plan = erp.plan_numbers(db, project, records)
    summary = plan.summary()
    if not dry_run and plan.assignments:
        erp.apply_numbers(db, project, user, plan)
        audit.record(db, actor=user, action="connector.erp_numbers", entity_type="project", entity_id=project.id,
                     project_id=project.id, related_ids=[i.id for i, _ in plan.assignments[:200]],
                     summary=f"ERP material numbers from {file.filename or 'a file'}: {summary['assigned']} assigned, "
                             f"{summary['unchanged']} unchanged",
                     details={"system": "erp", **summary, "file_sha256": erp.sha256(content),
                              "keys": [i.key for i, _ in plan.assignments[:200]]})
    db.commit()
    return {"dry_run": dry_run, "applied": not dry_run, "summary": summary, "rows": plan.rows[:500],
            "rows_shown": min(len(plan.rows), 500)}
