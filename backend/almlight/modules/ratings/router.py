"""Rating matrices (heat maps of the model's ``matrix`` fields), read only."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.modules.identity.models import User
from almlight.modules.projects.access import get_project
from almlight.modules.ratings import service

router = APIRouter(prefix="/projects/{project_key}", tags=["ratings"])


@router.get("/matrices", summary="Rating matrices of the information model (every matrix field)")
def matrices(project_key: str, user: User = Depends(current_user), db: Session = Depends(get_db),
             locale: str = Depends(ui_locale)) -> dict[str, Any]:
    return service.overview(db, get_project(db, project_key, user), locale)


@router.get("/matrices/{type_key}/{field_key}", summary="One rating matrix with the item count per cell")
def matrix(project_key: str, type_key: str, field_key: str, include_obsolete: bool = False,
           user: User = Depends(current_user), db: Session = Depends(get_db),
           locale: str = Depends(ui_locale)) -> dict[str, Any]:
    return service.detail(db, get_project(db, project_key, user), type_key, field_key, locale, include_obsolete)
