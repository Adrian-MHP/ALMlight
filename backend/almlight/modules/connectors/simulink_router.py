"""REST API of the Simulink connector: configuration per project, sync of a model line (dry run by default),
upload of model files, and the look-up of a model element's surrogate items — for the UI, CI jobs and MATLAB
scripts alike."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.core.errors import ValidationFailed
from almlight.core.schemas import form_flag
from almlight.modules.collab.router import flush_project
from almlight.modules.connectors import simulink_sync as service
from almlight.modules.connectors.router import DRY_RUN, MAX_FILE, _localised, _mapping
from almlight.modules.identity.models import User
from almlight.modules.projects.access import get_project

router = APIRouter(tags=["connectors"])
MAX_FILES = 60
MAX_UPLOAD = 200 * 1024 * 1024


class LineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=20)
    name: str = Field(max_length=100)
    repository_id: str = Field(max_length=40)
    path: str = Field(max_length=1000)
    branch: str | None = Field(default=None, max_length=255)
    document_branch_id: str | None = Field(default=None, max_length=40)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lines: list[LineIn] = Field(default_factory=list, max_length=service.MAX_LINES)
    scope: str = Field(default="structure", max_length=20)
    protected_states: list[str] = Field(default_factory=list, max_length=100)
    cleanup: bool = False
    mapping: dict[str, Any] = Field(default_factory=dict)


class SyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool = True
    fetch: bool = False
    cleanup: bool | None = None
    mapping: dict[str, Any] = Field(default_factory=dict)


@router.get("/projects/{project_key}/connectors/simulink/settings", summary="Simulink connector of the project")
def settings(project_key: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    return service.settings_out(db, project)


@router.put("/projects/{project_key}/connectors/simulink/settings",
            summary="Configure model lines, scope, mapping, protected states and cleanup (manager)")
def configure(project_key: str, body: SettingsIn, user: User = Depends(current_user),
              db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "manager")
    out = service.configure(db, project, user, body.model_dump())
    db.commit()
    return out


@router.post("/projects/{project_key}/connectors/simulink/lines/{line_id}/sync",
             summary="Synchronise a model line from its branch; dry run by default")
def sync(project_key: str, line_id: str, body: SyncIn, user: User = Depends(current_user),
         db: Session = Depends(get_db), locale: str = Depends(ui_locale)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "contributor")
    if not body.dry_run:
        flush_project(project.id)
    result = service.sync_line(db, project, user, line_id, dry_run=body.dry_run, mapping=body.mapping,
                               fetch=body.fetch, cleanup=body.cleanup)
    db.commit()
    return _localised(result, locale)


@router.post("/projects/{project_key}/connectors/simulink/import",
             summary="Import an uploaded model (.slx) with its link set (.slmx) and requirement sets (.slreqx); "
                     "dry run by default")
def upload(project_key: str, files: list[UploadFile] = File(...),
           dry_run_raw: str | None = Form(default=None, alias="dry_run", description=DRY_RUN),
           cleanup_raw: str | None = Form(default=None, alias="cleanup"),
           mapping: str | None = Form(default=None, description='{"types": {}, "relations": {}}'),
           user: User = Depends(current_user), db: Session = Depends(get_db),
           locale: str = Depends(ui_locale)) -> dict[str, Any]:
    dry_run = form_flag(dry_run_raw, True)
    project = get_project(db, project_key, user, "contributor")
    if len(files) > MAX_FILES:
        raise ValidationFailed(f"At most {MAX_FILES} files at once")
    read, total = [], 0
    for f in files:
        data = f.file.read(MAX_FILE + 1)
        total += len(data)
        if len(data) > MAX_FILE or total > MAX_UPLOAD:
            raise ValidationFailed("File too large")
        if not data:
            raise ValidationFailed("The file is empty")
        read.append((f.filename or "model.slx", data))
    if not dry_run:
        flush_project(project.id)
    result = service.import_files(db, project, user, read, dry_run=dry_run, mapping=_mapping(mapping),
                                  cleanup=form_flag(cleanup_raw, False) if cleanup_raw is not None else None)
    db.commit()
    return _localised(result, locale)


@router.get("/projects/{project_key}/connectors/simulink/elements",
            summary="The surrogate items of a model element (model:SID), per branch")
def elements(project_key: str, sid: str, branch: str | None = None, user: User = Depends(current_user),
             db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    project = get_project(db, project_key, user)
    return service.lookup(db, project, sid, branch)
