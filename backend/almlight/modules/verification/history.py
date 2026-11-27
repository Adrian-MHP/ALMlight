"""Result history of one test case: every record of the case across the runs of its project, newest first (ADR-0042).

A read model over ``test_records`` — no table, no stored result. The runs are always the case's own project's (every
writer of a record is project-scoped, and the query filters on it again), so nothing about a run needs redacting; the
far end that can lie in another project is the release a run is planned into (``planned_in`` may target ``BBB:REL-1``).
A reader who cannot read that project gets the marker ``{"project": KEY, "redacted": true}`` instead of the release
(ADR-0041): the row, ``total`` and ``summary`` are the same for every reader. Which version a record executed and
whether it is outdated come from :mod:`service` (``versions_for``, ``version_label_of``, ``is_fixed``), as in
``records_view``.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from almlight.core.errors import ValidationFailed
from almlight.core.schemas import UserDirectory
from almlight.modules.items import service as items_svc
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.planning import tree as plan_tree
from almlight.modules.projects.access import Viewer, may_read, redacted_ref
from almlight.modules.projects.models import Project
from almlight.modules.verification import service
from almlight.modules.verification.models import RESULTS, TestRecord

MAX_LIMIT = 500


def require_case(db: Session, project: Project, key: str) -> Item:
    """The test case with this key in this project — an item of another project is "not found", a different kind of
    item is refused."""
    item = items_svc.get_item(db, project, key)
    if item.type_key not in project.model.semantics.test_case_types:
        raise ValidationFailed(f"{item.key} is not a test case")
    return item


def require_release(db: Session, project: Project, key: str) -> Item:
    """A release (plan) of this project — another project's is "not found"."""
    item = items_svc.get_item(db, project, key)
    release_type = project.model.semantics.release_type
    if not release_type or item.type_key != release_type:
        raise ValidationFailed(f"{item.key} is not a release")
    return item


def _records_of_case(project: Project, tc: Item, release_ids: list[uuid.UUID] | None, *columns: Any) -> Select[Any]:
    """``select(columns)`` over the records of the case in live runs of this project, optionally only in runs planned
    into the given plans."""
    stmt = (select(*columns).select_from(TestRecord).join(Item, Item.id == TestRecord.run_id)
            .where(TestRecord.test_case_id == tc.id, Item.project_id == project.id, Item.deleted_at.is_(None)))
    if release_ids is not None:
        planned = project.model.semantics.planned_link
        stmt = stmt.where(TestRecord.run_id.in_(
            select(Link.source_id).where(Link.type_key == planned, Link.deleted_at.is_(None),
                                         Link.target_id.in_(release_ids))))
    return stmt


def _state(owner: Project, item: Item) -> tuple[str, str]:
    wf = owner.model.workflow_for(item.type_key)
    st = wf.state(item.state) if wf else None
    return item.state, st.label if st else item.state


def _planned_in(db: Session, project: Project, run_ids: list[uuid.UUID], *, viewer: Viewer
                ) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Per run the plans it is planned into; a plan of a project ``viewer`` cannot read is only its marker."""
    link_key = project.model.semantics.planned_link
    out: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)
    if not run_ids or project.model.link_type(link_key) is None:
        return out
    rows = db.execute(select(Link.source_id, Item).join(Item, Item.id == Link.target_id)
                      .where(Link.source_id.in_(run_ids), Link.type_key == link_key, Link.deleted_at.is_(None),
                             Item.deleted_at.is_(None)).order_by(Item.key)).all()
    owners: dict[uuid.UUID, Project | None] = {project.id: project}
    ranked: dict[uuid.UUID, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for run_id, target in rows:
        if not may_read(db, viewer, target.project_id, project):  # once per project in the session (cached)
            ranked[run_id].append((2, redacted_ref(db, target.project_id)))
            continue
        if target.project_id not in owners:
            owners[target.project_id] = db.get(Project, target.project_id)
        owner = owners[target.project_id] or project
        state, label = _state(owner, target)
        ref: dict[str, Any] = {"key": target.key, "title": target.title, "state": state, "state_label": label}
        if target.project_id != project.id:
            ref = {"project": owner.key, **ref}
        ranked[run_id].append((0 if target.project_id == project.id else 1, ref))
    for run_id, refs in ranked.items():
        out[run_id] = [ref for _, ref in sorted(refs, key=lambda r: r[0])]  # the project's own plans first (stable)
    return out


def _summary(db: Session, project: Project, tc: Item, release_ids: list[uuid.UUID] | None) -> dict[str, Any]:
    """The records of the case that match the release filter, by result — ignoring the result filter and the paging,
    so the result chips of a screen stay put while one of them is chosen."""
    rows = db.execute(_records_of_case(project, tc, release_ids, TestRecord.result, func.count(),
                                       func.max(TestRecord.executed_at)).group_by(TestRecord.result)).all()
    counts = {r: 0 for r in RESULTS}
    last: dict[str, Any] = {}
    for result, n, at in rows:
        counts[result] = counts.get(result, 0) + n
        last[result] = at
    passed_at, failed_at = last.get("passed"), last.get("failed")  # "failed" only: a blocked record is not one
    return {"records": sum(counts.values()), **{k: counts[k] for k in ("passed", "failed", "blocked", "skipped",
                                                                         "not_run")},
            "last_passed_at": passed_at.isoformat() if passed_at else None,
            "last_failed_at": failed_at.isoformat() if failed_at else None}


def test_history(db: Session, project: Project, tc: Item, *, results: Sequence[str] = (),
                 release: Item | None = None, subreleases: bool = True, limit: int = 100, offset: int = 0,
                 viewer: Viewer) -> dict[str, Any]:
    """Every record of ``tc`` in the runs of ``project``, newest first (``executed_at`` desc, unexecuted last, then
    the run's creation). ``results`` keeps only those results (``total`` follows it, ``summary`` does not);
    ``release`` keeps only records of runs planned into it (and into its sub-plans unless ``subreleases`` is false).

    ``viewer`` is required: a person, or ``SYSTEM_READER`` for work nobody is shown. It decides only how a plan of
    another project reads (its details, or the redaction marker) — never which rows, ``total`` or ``summary``."""
    release_ids = plan_tree.scope_ids(db, project, release.id, subreleases) if release is not None else None
    wanted = [r for r in dict.fromkeys(results) if r in RESULTS]  # a name that is no result matches nothing

    def narrowed(stmt: Select[Any]) -> Select[Any]:
        return stmt.where(TestRecord.result.in_(wanted)) if results else stmt

    total = db.execute(narrowed(_records_of_case(project, tc, release_ids, func.count()))).scalar_one()
    rows = db.execute(narrowed(_records_of_case(project, tc, release_ids, TestRecord, Item))
                      .order_by(TestRecord.executed_at.desc().nulls_last(), Item.created_at.desc(), TestRecord.id)
                      .limit(limit).offset(offset)).all()
    records = [r for r, _ in rows]
    versions = service.versions_for(db, records)
    users = UserDirectory(db)
    users.preload({r.executed_by for r in records})
    defect_ids = {r.defect_id for r in records if r.defect_id}
    defects = {d.id: d for d in db.execute(select(Item).where(
        Item.id.in_(defect_ids), Item.project_id == project.id, Item.deleted_at.is_(None))).scalars()} \
        if defect_ids else {}
    planned = _planned_in(db, project, list({run.id for _, run in rows}), viewer=viewer)
    items = []
    for r, run in rows:
        fixed = service.is_fixed(r)
        _, run_label = _state(project, run)
        d = defects.get(r.defect_id) if r.defect_id else None
        tester = users.ref(r.executed_by)
        items.append({
            "record_id": str(r.id),
            "run": {"key": run.key, "title": run.title, "state": run.state, "state_label": run_label,
                    "run_kind": run.fields.get("run_kind"), "build": run.fields.get("build"),
                    "environment": run.fields.get("environment"), "variant": run.fields.get("variant")},
            "planned_in": planned.get(run.id, []),
            "result": r.result,
            "tested_version_no": r.test_case_version_no if fixed else tc.version_no,
            "tested_version_label": service.version_label_of(r, tc, versions),
            "current_version_no": tc.version_no, "outdated": fixed and r.test_case_version_no < tc.version_no,
            "pinned": r.pinned, "source": r.source,
            "executed_by": tester.model_dump(mode="json") if tester else None,
            "executed_at": r.executed_at.isoformat() if r.executed_at else None,
            "duration_ms": r.duration_ms, "comment": r.comment,
            "defect": {"key": d.key, "title": d.title, "state": d.state, "state_label": _state(project, d)[1]}
            if d else None,
        })
    return {"test_case": {"key": tc.key, "title": tc.title, "version": tc.version_label,
                          "version_no": tc.version_no},
            "total": total, "limit": limit, "offset": offset, "summary": _summary(db, project, tc, release_ids),
            "items": items}
