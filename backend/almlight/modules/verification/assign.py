"""Assign a set of test cases to several test runs in one action (ADR-0042).

The request is validated as a whole first — every run, and the source once — and fails as a whole (404 / 422): those
errors would be the same for every run. What differs per run is its *state* (a completed or aborted run is frozen, a
full run cannot take more, a concurrent add): each run is added all-or-nothing in its own savepoint (the precedent of
``items/bulk.py``) and a refusal is *reported* for that run, not thrown, so five good runs are not lost to one closed
one. A dry run writes nothing and reports every refusal an apply would meet, so a caller who wants atomicity runs it
first. Runs are processed in ascending id order so that two concurrent calls take the row locks in the same order.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from almlight.core.errors import DomainError
from almlight.core.i18n import tr
from almlight.modules.audit import service as audit
from almlight.modules.identity.models import User
from almlight.modules.items.lifecycle import ensure_editable, state_def
from almlight.modules.items.models import Item
from almlight.modules.projects.models import Project
from almlight.modules.verification import selection, service
from almlight.modules.verification.schemas import Key, SelectionIn

MAX_RUNS = 20


class AssignIn(BaseModel):
    """Add the test cases of ``selection`` (any source) to each of ``runs`` (keys or ids of this project)."""

    model_config = ConfigDict(extra="forbid")

    runs: list[Key] = Field(min_length=1, max_length=MAX_RUNS)
    selection: SelectionIn


def _error(exc: DomainError, locale: str | None) -> dict[str, str]:
    return {"code": exc.code, "message": tr(exc.message, locale) or exc.message}


def _row(project: Project, run: Item, status: str, added: int, counts: dict[str, int] | None,
         error: dict[str, str] | None) -> dict[str, Any]:
    st = state_def(project, run)
    return {"key": run.key, "title": run.title, "state": run.state, "state_label": st.label if st else run.state,
            "status": status, "added": added, "counts": counts, "error": error}


def assign(db: Session, project: Project, actor: User, run_keys: list[str], src: SelectionIn, *, dry_run: bool,
           locale: str | None = None) -> dict[str, Any]:
    """The report of adding ``src`` to the runs ``run_keys``. ``dry_run`` reads only; otherwise the caller commits."""
    runs: dict[Any, Item] = {}
    for key in run_keys:  # request order, one entry per run
        run = service.require_run(db, project, key)  # 404: unknown, another project's, or not a run
        runs.setdefault(run.id, run)
    # the source, once, with no run: an unknown test case, a bad document or query, a misused run source fail the call
    cache: dict[Any, Any] = {}  # the expensive part of the source (a snapshot, a scan of earlier runs) is read once
    source = selection.resolve(db, project, None, src, actor, cache=cache).source
    report: dict[Any, dict[str, Any]] = {}
    changed: list[Item] = []
    for rid in sorted(runs):  # ascending id: concurrent callers take the locks in the same order
        run = runs[rid]
        try:
            if dry_run:
                ensure_editable(project, run)
                res = selection.resolve(db, project, run, src, actor, cache=cache)
                added = sum(1 for c in res.candidates if c.status == "new")
                selection.ensure_capacity(db, run, added)
                counts, pins = res.counts, res.counts["pinned_existing"]
            else:
                with db.begin_nested():
                    result = selection.apply(db, project, actor, run, src, cache=cache)
                added, counts = result.added, result.resolved.counts
                pins = counts["pinned_existing"]
        except DomainError as exc:  # the savepoint is rolled back: no record, audit entry or event of this run
            report[rid] = _row(project, run, "refused", 0, None, _error(exc, locale))
            continue
        did = bool(added or pins)
        if did:
            changed.append(run)
        report[rid] = _row(project, run, "added" if did else "nothing_to_add", added, counts, None)
    rows = [report[rid] for rid in runs]  # back to the order of the request
    summary = {"runs": len(rows), "changed": sum(1 for r in rows if r["status"] == "added"),
               "nothing_to_add": sum(1 for r in rows if r["status"] == "nothing_to_add"),
               "refused": sum(1 for r in rows if r["status"] == "refused"), "added": sum(r["added"] for r in rows)}
    if not dry_run and changed:  # one line in the project feed for the whole action
        audit.record(db, actor=actor, action="testrun.cases_assigned", entity_type="project", entity_id=project.id,
                     project_id=project.id, summary=f"Assigned test cases to {len(changed)} run(s)",
                     details={"source": source, "refused": summary["refused"],
                              "runs": [{"key": r["key"], "status": r["status"], "added": r["added"]} for r in rows]},
                     related_ids=[r.id for r in changed])
    return {"dry_run": dry_run, "source": source, "ok": summary["refused"] == 0, "summary": summary, "runs": rows}
