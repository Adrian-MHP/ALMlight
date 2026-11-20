"""CI result import in several formats (JUnit, TestNG, NUnit, xUnit.net, TRX, Robot Framework, Cucumber, behave).

Included by `router.py`; its routes share the verification router's prefix and tag.
"""
from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user
from almlight.core.errors import ValidationFailed
from almlight.core.schemas import form_flag
from almlight.modules.identity.models import User
from almlight.modules.projects.access import get_project
from almlight.modules.verification import ci_import
from almlight.modules.verification.ci import CHOICES, parse_report
from almlight.modules.verification.limits import MAX_FILE

# No prefix of its own: `router.include_router(...)` in router.py puts this router under the verification router's
# "/projects/{project_key}"; a prefix here would be applied twice.
router = APIRouter(tags=["verification"])


@router.post("/test-runs/import-ci", summary="Create a test run from CI results in any supported format")
def import_ci(project_key: str, file: UploadFile = File(...),
              fmt: str = Form(default="auto", alias="format", description="|".join(CHOICES)),
              title: str | None = Form(default=None), environment: str | None = Form(default=None),
              build: str | None = Form(default=None), variant: str | None = Form(default=None),
              dry_run_raw: str | None = Form(default=None, alias="dry_run",
                                             description="true: report what would be imported, write nothing "
                                                         "(default false: this is the token-driven CI call)"),
              user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """JUnit, TestNG, NUnit (3 and 2.6), xUnit.net, VSTest TRX, Robot Framework ``output.xml``, Cucumber JSON and
    behave JSON. The format is detected from the content (``format=auto``); a named format that the file contradicts
    is refused. Results are matched like in ``import-junit``; names that match no test case are reported, never
    invented."""
    dry_run = form_flag(dry_run_raw, False)
    project = get_project(db, project_key, user, "contributor")
    content = file.file.read(MAX_FILE + 1)
    if len(content) > MAX_FILE:
        raise ValidationFailed("Result file too large", {"reason": "file_too_large"})
    report = parse_report(content, fmt)
    result = ci_import.import_results(db, project, user, report, title=title, environment=environment, build=build,
                                      variant=variant, dry_run=dry_run,
                                      source={"file": (file.filename or "")[:200],
                                              "sha256": hashlib.sha256(content).hexdigest()})
    db.commit()
    run = result["run"]
    return {"dry_run": dry_run, "format": report.format, "run": run.key if run else None,
            "state": run.state if run else None, "cases": result["cases"], "matched": result["matched"],
            "unmatched": result["unmatched"], "unmatched_total": result["unmatched_total"],
            "ambiguous": result["ambiguous"], "summary": result["summary"], "ignored": result["ignored"],
            "preview": result["preview"]}
