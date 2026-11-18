"""Function orientation: functional chains, evidence reuse per configuration and the shelf of function building
blocks. Read-only views over the item/link model (ADR-0036); every project member may read them. A view reports
``{"enabled": false}`` when the project's model does not bind it (see ``semantics`` in docs/07)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user
from almlight.modules.functional import service
from almlight.modules.identity.models import User
from almlight.modules.projects.access import get_project

router = APIRouter(prefix="/projects/{project_key}/functional", tags=["functional"])

VariantParam = Annotated[str | None, Query(max_length=64, description="Key of a variant (a configuration)")]


class SelectionIn(BaseModel):
    selection: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=500)


@router.get("/evidence", summary="Evidence status of the compliance requirements for a variant")
def evidence(project_key: str, variant: VariantParam = None, user: User = Depends(current_user),
             db: Session = Depends(get_db)) -> dict[str, Any]:
    """Per compliance requirement: evidence available, to be rechecked, in progress or missing, the physical tests
    that can be reused, and the nearest other variants. Without ``variant`` only the variants are listed."""
    return service.evidence_view(db, get_project(db, project_key, user), variant=variant)


@router.post("/evidence", summary="Evidence status of the compliance requirements for an ad-hoc feature selection")
def evidence_for_selection(project_key: str, body: SelectionIn, user: User = Depends(current_user),
                           db: Session = Depends(get_db)) -> dict[str, Any]:
    """The same computation for a selection that is not stored as a variant, e.g. in the offer phase. Writes nothing."""
    return service.evidence_view(db, get_project(db, project_key, user), selection=body.selection)


@router.get("/chains", summary="Functional chains with a roll-up of requirements, tests and evidence")
def chains(project_key: str, variant: VariantParam = None, user: User = Depends(current_user),
           db: Session = Depends(get_db)) -> dict[str, Any]:
    return service.chains_view(db, get_project(db, project_key, user), variant=variant)


@router.get("/chains/{chain_key}", summary="One functional chain, assembled, with its gaps")
def chain(project_key: str, chain_key: str, variant: VariantParam = None, user: User = Depends(current_user),
          db: Session = Depends(get_db)) -> dict[str, Any]:
    return service.chain_view(db, get_project(db, project_key, user), chain_key, variant=variant)


@router.get("/shelf", summary="Function building blocks against the features they are offered on")
def shelf(project_key: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return service.shelf_view(db, get_project(db, project_key, user))
