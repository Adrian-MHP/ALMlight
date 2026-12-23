"""Connectors to tools outside Ariadne: Enterprise Architect, medini analyze, SysML v2 servers (catalogue includes
Git and ReqIF, which have their own pages)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core import secretbox
from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.core.errors import ValidationFailed
from almlight.core.i18n import tr
from almlight.core.schemas import form_flag
from almlight.modules.audit import service as audit
from almlight.modules.collab.router import flush_project
from almlight.modules.connectors import ea, medini, pipeline, sysml
from almlight.modules.connectors.base import CATALOGUE
from almlight.modules.identity.models import User
from almlight.modules.integrations.models import IntegrationSetting
from almlight.modules.io.router import ExportFilter
from almlight.modules.items import service as items_svc
from almlight.modules.items.models import Item
from almlight.modules.projects import marking
from almlight.modules.projects.access import get_project
from almlight.modules.projects.models import Project

router = APIRouter(tags=["connectors"])
DRY_RUN = "true (default): preview only; false: apply"
MAX_FILE = 100 * 1024 * 1024


def _read(file: UploadFile) -> bytes:
    content = file.file.read(MAX_FILE + 1)
    if len(content) > MAX_FILE:
        raise ValidationFailed("File too large")
    if not content:
        raise ValidationFailed("The file is empty")
    return content


def _mapping(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        raise ValidationFailed("mapping must be JSON") from None
    if not isinstance(value, dict):
        raise ValidationFailed("mapping must be a JSON object")
    return value


def _localised(result: dict[str, Any], locale: str) -> dict[str, Any]:
    result["warnings"] = [tr(w, locale) for w in result["warnings"]]
    result["errors"] = [tr(e, locale) for e in result["errors"]]
    return result


def _items(db: Session, project: Project, user: User, f: ExportFilter, types: set[str]) -> list[Item]:
    query = f.query(project, user)
    if query is None:
        rows = db.execute(select(Item).where(Item.project_id == project.id, Item.type_key.in_(types),
                                             Item.deleted_at.is_(None)).order_by(Item.type_key, Item.seq)).scalars()
        return list(rows)
    items, _ = items_svc.query_items(db, project, query, max_limit=5000)
    return [i for i in items if i.type_key in types]


@router.get("/connectors", summary="Available connectors")
def catalogue(_: User = Depends(current_user)) -> list[dict[str, Any]]:
    return CATALOGUE


# --- Enterprise Architect -------------------------------------------------------------------------------------


@router.post("/projects/{project_key}/connectors/ea/import",
             summary="Import an Enterprise Architect model (.qea/.qeax or XMI 2.1); dry run by default")
def ea_import(project_key: str, file: UploadFile = File(...),
              dry_run_raw: str | None = Form(default=None, alias="dry_run", description=DRY_RUN),
              mapping: str | None = Form(default=None, description='{"types": {}, "relations": {}, "document": key}'),
              user: User = Depends(current_user), db: Session = Depends(get_db),
                locale: str = Depends(ui_locale)) -> dict[str, Any]:
    dry_run = form_flag(dry_run_raw, True)
    project = get_project(db, project_key, user, "contributor")
    model = ea.parse(file.filename or "model.xmi", _read(file))
    if not dry_run:
        flush_project(project.id)
    result = pipeline.run_import(db, project, user, model, ea.suggestion(project, model), mapping=_mapping(mapping),
                                 dry_run=dry_run, own_id=ea.own_id)
    db.commit()
    return _localised(result, locale)


@router.get("/projects/{project_key}/connectors/ea/export.xmi", summary="Export items as Enterprise Architect XMI 2.1")
def ea_export(project_key: str, f: ExportFilter = Depends(), user: User = Depends(current_user),
              db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user)
    items = _items(db, project, user, f, set(ea.TYPE_OUT))
    stamp = marking.effective(db, project, ids=[i.id for i in items], locale=locale)
    return marking.deliver(db, project, user, ea.export_xmi(db, project, items, stamp), f"{project.key}-ea.xmi",
                           "application/xml", kind="ea.xmi", stamp=stamp, count=len(items))


@router.post("/projects/{project_key}/connectors/ea/writeback",
             summary="Write items into a copy of an EA model (.qea): update known elements, add new ones")
def ea_writeback(project_key: str, file: UploadFile = File(...), package: str = Form(...),
                 ql: str | None = Form(default=None), user: User = Depends(current_user),
                 db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user, "contributor")
    f = ExportFilter(type=None, q=None, state=None, suspect=None, link_type=None, link_dir="out", link_exists=None,
                     planned_in=None, cond=None, ql=ql or None, sort="key")
    items = _items(db, project, user, f, set(ea.TYPE_OUT))
    data, counts = ea.writeback_qea(db, project, _read(file), items, package)
    audit.record(db, actor=user, action="connector.exported", entity_type="project", entity_id=project.id,
                 project_id=project.id, summary=f"Enterprise Architect write-back into {file.filename}: "
                 f"{counts['created']} created, {counts['updated']} updated, {counts['connectors']} connectors",
                 details=counts)
    db.commit()
    name = (file.filename or "model.qea").rsplit(".", 1)[0] + "-ariadne.qea"
    # the file is a copy of the customer's own EA database: header, file name and audit carry the marking, its
    # contents are not rewritten
    stamp = marking.effective(db, project, ids=[i.id for i in items], locale=locale)
    return marking.deliver(db, project, user, data, name, "application/octet-stream", kind="ea.writeback",
                           stamp=stamp, count=len(items), extra={"X-Ariadne-Counts": json.dumps(counts)})


# --- medini analyze -------------------------------------------------------------------------------------------


@router.post("/projects/{project_key}/connectors/medini/import",
             summary="Import a medini analyze HARA or FMEA table (.xlsx/.csv); dry run by default")
def medini_import(project_key: str, file: UploadFile = File(...), kind: str = Form(..., pattern="^(hara|fmea)$"),
                  dry_run_raw: str | None = Form(default=None, alias="dry_run", description=DRY_RUN),
                  mapping: str | None = Form(default=None),
                  user: User = Depends(current_user), db: Session = Depends(get_db),
                locale: str = Depends(ui_locale)) -> dict[str, Any]:
    dry_run = form_flag(dry_run_raw, True)
    project = get_project(db, project_key, user, "contributor")
    model = medini.parse(kind, file.filename or f"{kind}.xlsx", _read(file))
    if not dry_run:
        flush_project(project.id)
    result = pipeline.run_import(db, project, user, model, medini.suggestion(project, model),
                                 mapping=_mapping(mapping), dry_run=dry_run)
    db.commit()
    return _localised(result, locale)


@router.get("/projects/{project_key}/connectors/medini/{kind}.xlsx", summary="HARA or FMEA as Excel for medini analyze")
def medini_export(project_key: str, kind: str, user: User = Depends(current_user),
                  db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> Response:
    project = get_project(db, project_key, user)
    if kind not in ("hara", "fmea"):
        raise ValidationFailed("Choose hara or fmea")
    table = medini.hara_table if kind == "hara" else medini.fmea_table
    rows, reached = table(db, project, viewer=user)
    # the sheet names hazards or risks and the goals and actions linked to them: the project's highest marking, and
    # each other project whose goals or actions are in the sheet (key, title, safe state, FTTI) with its own marking
    stamp, shares = marking.of_project_reaching(db, project, reached, locale=locale)
    data = medini.workbook(kind, rows, stamp)
    return marking.deliver(db, project, user, data, f"{project.key}-{kind}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", kind=f"medini.{kind}",
                           stamp=stamp, count=sum(s.count for s in shares) if stamp else 0, shares=shares)


# --- SysML v2 -------------------------------------------------------------------------------------------------


class SysmlSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(max_length=500)
    project_id: str | None = Field(default=None, max_length=100)
    token: str | None = Field(default=None, max_length=1000)
    clear_token: bool = False
    link_template: str | None = Field(default=None, max_length=500)  # element link; empty = the API's own address


class SysmlImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mapping: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = True
    refresh: bool = False


def _sysml_setting(db: Session, project: Project) -> IntegrationSetting | None:
    return db.execute(select(IntegrationSetting).where(IntegrationSetting.project_id == project.id,
                                                       IntegrationSetting.system == "sysml")).scalar_one_or_none()


def _sysml_out(s: IntegrationSetting | None) -> dict[str, Any]:
    if s is None:
        return {"configured": False}
    return {"configured": True, "base_url": s.settings.get("base_url"), "project_id": s.settings.get("project_id"),
            "project_name": s.settings.get("project_name"), "has_token": bool(s.secret),
            "link_template": s.settings.get("link_template"), "default_link": sysml.DEFAULT_LINK}


@router.get("/projects/{project_key}/connectors/sysml/settings", summary="SysML v2 server of the project")
def sysml_settings(project_key: str, user: User = Depends(current_user),
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    return _sysml_out(_sysml_setting(db, project))


@router.put("/projects/{project_key}/connectors/sysml/settings", summary="Configure the SysML v2 server (manager)")
def sysml_configure(project_key: str, body: SysmlSettingsIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "manager")
    base = sysml.check_base(body.base_url)
    s = _sysml_setting(db, project)
    # a stored token belongs to the server it was entered for: a new address needs a new token, otherwise whoever
    # may change the address could send the token to a server of their choice
    moved = s is not None and s.settings.get("base_url") != base
    token = body.token or (secretbox.unseal(s.secret) if s and s.secret and not body.clear_token and not moved
                           else None)
    names = {p["id"]: p["name"] for p in sysml.list_projects(base, token)}
    if body.project_id and body.project_id not in names:
        raise ValidationFailed("The SysML v2 project does not exist on the server")
    template = (sysml.check_link_template(body.link_template) if "link_template" in body.model_fields_set
                else (s.settings.get("link_template") if s else None))
    settings = {"base_url": base, "project_id": body.project_id, "project_name": names.get(body.project_id or ""),
                "link_template": template}
    had_token = bool(s and s.secret)
    if s is None:
        s = IntegrationSetting(project_id=project.id, system="sysml", enabled=True, secret="", settings=settings)
        db.add(s)
    s.settings = settings
    if body.token:
        s.secret = secretbox.seal(body.token)
    elif body.clear_token or moved:
        s.secret = ""
    audit.record(db, actor=user, action="connector.configured", entity_type="project", entity_id=project.id,
                 project_id=project.id, summary=f"Configured SysML v2 server {base} for {project.key}",
                 details={"base_url": base, "project": settings["project_name"],
                          # what happened to the token, never the token
                          "token_changed": bool(body.token),
                          "token_cleared": bool(body.clear_token and had_token and not body.token),
                          "token_dropped_on_move": bool(moved and had_token and not body.token)})
    db.commit()
    return {**_sysml_out(s), "projects": [{"id": k, "name": v} for k, v in names.items()]}


@router.post("/projects/{project_key}/connectors/sysml/import",
             summary="Import from the SysML v2 server; dry run by default")
def sysml_import(project_key: str, body: SysmlImportIn, user: User = Depends(current_user),
                 db: Session = Depends(get_db),
                locale: str = Depends(ui_locale)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "contributor")
    s = _sysml_setting(db, project)
    if s is None or not s.settings.get("project_id"):
        raise ValidationFailed("Configure the SysML v2 server and project first")
    base, pid = s.settings["base_url"], s.settings["project_id"]
    elements, name, commit = sysml.fetch(base, pid, secretbox.unseal(s.secret) if s.secret else None, body.refresh,
                                          owner=str(project.id))
    model = sysml.to_model(elements, base, pid, name, commit=commit, link_template=s.settings.get("link_template"))
    if not body.dry_run:
        flush_project(project.id)
    result = pipeline.run_import(db, project, user, model, sysml.suggestion(project, model), mapping=body.mapping,
                                 dry_run=body.dry_run)
    db.commit()
    return _localised(result, locale)
