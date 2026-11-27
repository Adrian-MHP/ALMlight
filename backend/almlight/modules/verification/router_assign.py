"""Assign test cases to several test runs in one action (ADR-0042).

Included by `router.py`; its routes share the verification router's prefix and tag.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.modules.identity.models import User
from almlight.modules.projects.access import get_project
from almlight.modules.verification import assign

# No prefix of its own: `router.include_router(...)` in router.py puts this router under "/projects/{project_key}".
router = APIRouter(tags=["verification"])


@router.post("/test-runs/assign", summary="Add a selection of test cases to several test runs")
def assign_to_runs(project_key: str, body: assign.AssignIn,
                   dry_run: bool = Query(default=True, description="true (default): preview only; false: add"),
                   user: User = Depends(current_user), db: Session = Depends(get_db),
                   locale: str = Depends(ui_locale)) -> dict[str, Any]:
    """An unknown run, test case, document or query fails the whole call and writes nothing. A run that cannot take
    the cases (completed or aborted, full, changed at the same time) is reported as ``refused`` with its error; the
    other runs are filled. Each run is all-or-nothing. A dry run reports the same without writing."""
    project = get_project(db, project_key, user, "contributor")
    result = assign.assign(db, project, user, body.runs, body.selection, dry_run=dry_run, locale=locale)
    if not dry_run:
        db.commit()
    return result
