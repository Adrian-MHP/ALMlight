"""Verification roll-up of a plan: what the test runs planned into a release (and its sub-plans) say about the test
cases planned there (ADR-0042, docs/12).

Counting rule: the result of a case *within the runs planned into the scope* is picked by the one rule of
ADR-0037 — :func:`service.pick_latest` and :func:`service.test_case_status` — nothing is restated here. The vocabulary
is the one of a requirement's verification status: ``failed`` (failed or blocked) > ``retest`` (the result is for an
older version of the case) > ``not_run`` (no result, or skipped) > ``passed``.

What the reader cannot read (ADR-0041): a test case of a project they cannot open counts as *not run* and is only
counted (``hidden.cases``); a test run of such a project contributes no cases (they are unknowable) and is only
counted (``hidden.runs``). The status is never ``passed`` while anything is hidden. Neither figure names a project.
The block is computed on request from narrow columns (no step results, no comments).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, NamedTuple

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased

from almlight.modules.items.models import Item
from almlight.modules.projects.access import Viewer, may_read, project_keys
from almlight.modules.projects.models import Project
from almlight.modules.verification import service
from almlight.modules.verification.metrics import pct
from almlight.modules.verification.models import TestRecord

MAX_RUN_ROWS = 100
MAX_FAILING = 50
ORDER = ("failed", "retest", "not_run", "passed")  # worst first; the same order as a requirement's status


def enabled(project: Project) -> bool:
    """The model has test runs *and* can plan them (or their test cases) into a release; otherwise the plan has no
    ``verification`` block at all."""
    sem = project.model.semantics
    if not sem.test_run_type or project.model.item_type(sem.test_run_type) is None:
        return False
    planned = project.model.link_type(sem.planned_link)
    if planned is None:
        return False
    return "*" in planned.sources or any(t in planned.sources for t in (sem.test_run_type, *sem.test_case_types))


class _Case(NamedTuple):
    """What the roll-up needs of a test case: no fields, no description."""

    id: uuid.UUID
    key: str
    title: str
    version_no: int
    project_id: uuid.UUID


def release_verification(db: Session, project: Project, planned: list[tuple[Item, Any]], *, with_items: bool,
                         viewer: Viewer) -> dict[str, Any] | None:
    """The block for the items ``planned`` into a plan's scope (``(item, plan id)`` pairs, hidden ones included —
    the caller reads them with their projects, before dropping what ``viewer`` cannot see), or ``None`` when the model
    has no test runs to roll up. ``with_items`` adds the per-run rows and the failing cases (capped).
    ``viewer`` is required: a person, or ``SYSTEM_READER`` for a computation nobody is shown."""
    if not enabled(project):
        return None
    owners: dict[uuid.UUID, Project] = {project.id: project}
    cases: dict[uuid.UUID, _Case] = {}     # test cases planned into the scope that the reader can read
    runs: dict[uuid.UUID, Item] = {}       # test runs planned into the scope that the reader can read
    hidden_cases: set[uuid.UUID] = set()
    hidden_runs: set[uuid.UUID] = set()
    for item, _plan in planned:
        if item.id in cases or item.id in runs or item.id in hidden_cases or item.id in hidden_runs:
            continue  # planned into two sub-plans: counted once
        owner = owners.get(item.project_id)
        if owner is None:  # classified with the model of the item's own project (ADR-0041 decision 5)
            owner = owners[item.project_id] = db.get(Project, item.project_id)  # type: ignore[assignment]
        sem = owner.model.semantics
        is_run = bool(sem.test_run_type) and item.type_key == sem.test_run_type
        if not is_run and item.type_key not in sem.test_case_types:
            continue  # requirements, tasks ... are progress, not verification
        if not may_read(db, viewer, item.project_id, project):
            (hidden_runs if is_run else hidden_cases).add(item.id)
        elif is_run:
            runs[item.id] = item
        else:
            cases[item.id] = _Case(item.id, item.key, item.title, item.version_no, item.project_id)

    run_ids = list(runs)
    per_run: dict[uuid.UUID, dict[str, int]] = defaultdict(lambda: {"total": 0, "executed": 0, "passed": 0,
                                                                    "failed": 0, "not_run": 0})
    executed: dict[uuid.UUID, list[Any]] = {}  # per case, newest first: at most two records (see _newest)
    if run_ids:
        run_item, case_item = aliased(Item), aliased(Item)

        def records_of(*columns: Any) -> Select[Any]:
            """``select(columns)`` over the records of the readable runs. A record never reaches a case of another
            project than its run's: defence in depth, as in ``latest_results``."""
            return (select(*columns).select_from(TestRecord)
                    .join(run_item, run_item.id == TestRecord.run_id)
                    .join(case_item, case_item.id == TestRecord.test_case_id)
                    .where(TestRecord.run_id.in_(run_ids), case_item.project_id == run_item.project_id))

        # the universe: cases that only appear through a record (they lie in the project of their run)
        for row in db.execute(records_of(case_item.id, case_item.key, case_item.title, case_item.version_no,
                                         case_item.project_id).where(case_item.deleted_at.is_(None)).distinct()):
            cases.setdefault(row.id, _Case(*row))
        if with_items:  # the figures of each run, counted in the database
            for rid, result, n in db.execute(records_of(TestRecord.run_id, TestRecord.result, func.count())
                                             .where(case_item.deleted_at.is_(None))  # the cases of the block above
                                             .group_by(TestRecord.run_id, TestRecord.result)):
                line = per_run[rid]
                line["total"] += n
                if result == "not_run":
                    line["not_run"] += n
                    continue
                line["executed"] += n
                bucket = "passed" if result == "passed" else "failed" if result in ("failed", "blocked") else "not_run"
                line[bucket] += n
        for rec in _newest(db, records_of, case_item):
            executed.setdefault(rec.test_case_id, []).append(rec)

    counts = {s: 0 for s in ORDER}
    deciding: dict[uuid.UUID, Any] = {}
    status_of: dict[uuid.UUID, str] = {}
    for cid, tc in cases.items():
        rec = service.pick_latest(executed.get(cid, ()), tc.version_no)  # type: ignore[arg-type]
        status = service.test_case_status(rec, tc.version_no)  # type: ignore[arg-type]
        status_of[cid] = status
        counts[status] += 1
        if rec is not None:
            deciding[cid] = rec
    counts["not_run"] += len(hidden_cases)  # what the reader cannot see never makes the release look verified
    total = len(cases) + len(hidden_cases)
    status = next((s for s in ORDER if counts[s]), "none")
    if (hidden_runs or hidden_cases) and status in ("passed", "none"):
        status = "not_run"
    by_kind: dict[str, int] = defaultdict(int)
    for r in runs.values():
        by_kind[str(r.fields.get("run_kind") or "unspecified")] += 1
    out: dict[str, Any] = {
        "status": status,
        "cases": {"total": total, "passed": counts["passed"], "failed": counts["failed"],
                  "retest": counts["retest"], "not_run": counts["not_run"], "executed": total - counts["not_run"],
                  "pct_passed": pct(counts["passed"], total)},
        "runs": {"total": len(runs), "by_kind": dict(sorted(by_kind.items()))},
        "hidden": {"cases": len(hidden_cases), "runs": len(hidden_runs)},
    }
    if with_items:
        out["run_rows"] = _run_rows(project, owners, runs, per_run)
        failing = _failing(db, project, cases, runs, status_of, deciding)
        out["failing"], out["failing_total"] = failing[:MAX_FAILING], len(failing)
    return out


def _newest(db: Session, records_of: Any, case_item: Any) -> list[Any]:
    """Per case, the executed records the counting rule can pick from, newest first: the newest one, and the newest
    one on the case's current version (only there when it is older). Together they hold what
    :func:`service.pick_latest` needs of the whole history — the roll-up reads two rows per case, not every record."""
    columns = (TestRecord.id, TestRecord.run_id, TestRecord.test_case_id, TestRecord.result, TestRecord.executed_at,
               TestRecord.test_case_version_no)
    order = (TestRecord.test_case_id, TestRecord.executed_at.desc().nulls_last(), TestRecord.id)
    executed = records_of(*columns).where(TestRecord.result != "not_run", case_item.deleted_at.is_(None))
    newest = {r.test_case_id: r for r in db.execute(
        executed.order_by(*order).distinct(TestRecord.test_case_id))}.values()
    current = {r.test_case_id: r for r in db.execute(
        executed.where(TestRecord.test_case_version_no >= case_item.version_no)
        .order_by(*order).distinct(TestRecord.test_case_id))}
    out: list[Any] = []
    for rec in newest:
        out.append(rec)
        head = current.get(rec.test_case_id)
        if head is not None and head.id != rec.id:
            out.append(head)
    return out


def _run_rows(project: Project, owners: dict[uuid.UUID, Project], runs: dict[uuid.UUID, Item],
              per_run: dict[uuid.UUID, dict[str, int]]) -> list[dict[str, Any]]:
    """One row per readable run, in run order: its own counts (failed folds in blocked, not run folds in skipped)."""
    out = []
    for run in sorted(runs.values(), key=lambda r: (r.project_id != project.id, r.type_key, r.seq))[:MAX_RUN_ROWS]:
        owner = owners[run.project_id]
        wf = owner.model.workflow_for(run.type_key)
        st = wf.state(run.state) if wf else None
        row = {"key": run.key, "title": run.title, "run_kind": run.fields.get("run_kind"), "state": run.state,
               "state_label": st.label if st else run.state, **per_run.get(run.id, {
                   "total": 0, "executed": 0, "passed": 0, "failed": 0, "not_run": 0})}
        if run.project_id != project.id:
            row["project"] = owner.key
        out.append(row)
    return out


def _failing(db: Session, project: Project, cases: dict[uuid.UUID, _Case], runs: dict[uuid.UUID, Item],
             status_of: dict[uuid.UUID, str], deciding: dict[uuid.UUID, Any]) -> list[dict[str, Any]]:
    """The cases whose counting result failed, with the run that decided it (readable cases only: a hidden case is
    never named)."""
    keys = project_keys(db, {c.project_id for c in cases.values()})
    out = []
    for cid, st in status_of.items():
        if st != "failed":
            continue
        tc, rec = cases[cid], deciding[cid]
        row = {"key": tc.key, "title": tc.title, "result": rec.result, "run": runs[rec.run_id].key,
               "executed_at": rec.executed_at.isoformat() if rec.executed_at else None}
        if tc.project_id != project.id:
            row["project"] = keys.get(tc.project_id, "")
        out.append(row)
    out.sort(key=lambda r: (r["executed_at"] or "", r["key"]), reverse=True)  # the latest failure first
    return out
