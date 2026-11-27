"""Result history of a test case across runs and releases (ADR-0042).

Included by `router.py`; its routes share the verification router's prefix and tag.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user
from almlight.modules.identity.models import User
from almlight.modules.projects.access import get_project
from almlight.modules.verification import history
from almlight.modules.verification.schemas import Key, ResultName

# No prefix of its own: `router.include_router(...)` in router.py puts this router under "/projects/{project_key}".
router = APIRouter(tags=["verification"])


@router.get("/items/{item_key}/test-history", summary="Every result of a test case across runs and releases")
def test_history(project_key: str, item_key: str,
                 result: list[ResultName] | None = Query(default=None, description="Only these results (repeatable)"),
                 release: Key | None = Query(default=None, description="Only runs planned into this release"),
                 subreleases: bool = Query(default=True, description="With release: its sub-plans too"),
                 limit: int = Query(default=100, ge=1, le=history.MAX_LIMIT), offset: int = Query(default=0, ge=0),
                 user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Newest first. ``total`` follows the ``result`` filter; ``summary`` counts the records that match ``release``
    only, so result chips stay stable. A plan of another project the reader cannot read is
    ``{"project": KEY, "redacted": true}`` — the row, ``total`` and ``summary`` are the same for every reader."""
    project = get_project(db, project_key, user)
    tc = history.require_case(db, project, item_key)
    plan = history.require_release(db, project, release) if release else None
    return history.test_history(db, project, tc, results=result or (), release=plan, subreleases=subreleases,
                                limit=limit, offset=offset, viewer=user)
