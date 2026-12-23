"""Run metrics: progress, results, defects, time, testers and requirement coverage of one test run (docs/12)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from almlight.core.db import utcnow
from almlight.core.schemas import UserDirectory
from almlight.modules.identity.models import User
from almlight.modules.items import query as item_query
from almlight.modules.items import service as items_svc
from almlight.modules.items.lifecycle import state_def
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects.access import Viewer, may_read, project_keys
from almlight.modules.projects.models import Project
from almlight.modules.verification import service
from almlight.modules.verification.models import RESULTS, TestRecord
from almlight.modules.verification.service import DOCUMENT_SOURCES
from almlight.modules.workflow.models import WorkflowEvent

MAX_COVERAGE_ROWS = 200
CLOSED_DEFECT = ("closed", "released", "obsolete")  # state categories of a defect that is no longer open


def pct(part: int, whole: int) -> int:
    """A percentage rounded half up (0 for an empty whole)."""
    return int(100 * part / whole + 0.5) if whole else 0


def _iso(dt: Any) -> str | None:
    return dt.isoformat() if dt else None


def template_of(db: Session, project: Project, run_ids: list[Any]) -> dict[Any, Item]:
    """The template each run was created from (``created_from`` link), if the model has templates."""
    link = project.model.semantics.test_run_template_link
    if not run_ids or project.model.link_type(link) is None:
        return {}
    rows = db.execute(
        select(Link.source_id, Item).join(Item, Item.id == Link.target_id)
        .where(Link.source_id.in_(run_ids), Link.type_key == link, Link.deleted_at.is_(None),
               Item.deleted_at.is_(None), Item.project_id == project.id)).all()
    return {rid: tpl for rid, tpl in rows}


def run_block(db: Session, project: Project, run: Item, users: UserDirectory) -> dict[str, Any]:
    """The run's own properties, as the summary and the exports show them."""
    sem = project.model.semantics
    st = state_def(project, run)
    planned = db.execute(
        select(Item.key).join(Link, Link.target_id == Item.id)
        .where(Link.source_id == run.id, Link.type_key == sem.planned_link, Link.deleted_at.is_(None),
               Item.deleted_at.is_(None), Item.project_id == project.id).order_by(Item.key)).scalars().all() \
        if project.model.link_type(sem.planned_link) else []
    tpl = template_of(db, project, [run.id]).get(run.id)
    owner = users.ref(run.owner_id)
    return {
        "key": run.key, "title": run.title, "state": run.state, "state_label": st.label if st else run.state,
        "frozen": bool(st and st.frozen), "run_kind": run.fields.get("run_kind"), "build": run.fields.get("build"),
        "environment": run.fields.get("environment"), "variant": run.fields.get("variant"),
        "planned_date": run.fields.get("planned_date"),
        "parameters": run.fields.get(sem.test_run_parameters_field) or [],
        "template": {"key": tpl.key, "title": tpl.title} if tpl else None, "planned_in": list(planned),
        "owner": owner.model_dump(mode="json") if owner else None,
        "created_at": _iso(run.created_at), "updated_at": _iso(run.updated_at),
    }


def _time(db: Session, project: Project, run: Item, rows: list[tuple[TestRecord, Item]]) -> dict[str, Any]:
    executed = [r for r, _ in rows if r.executed_at is not None]
    durations = [r.duration_ms for r, _ in rows if r.executed_at is not None and r.duration_ms is not None]
    total = sum(durations)
    stamps = sorted(r.executed_at for r in executed)
    wf = project.model.workflow_for(run.type_key)
    events = db.execute(select(WorkflowEvent).where(WorkflowEvent.item_id == run.id)
                        .order_by(WorkflowEvent.created_at)).scalars().all()
    started = None
    finished = None
    if wf is not None:
        initial = wf.initial_state.key
        started = next((e.created_at for e in events if e.from_state == initial and e.to_state != initial), None)
        closed = wf.state(run.state)
        if closed is not None and closed.category == "closed":
            finished = next((e.created_at for e in reversed(events)
                             if (s := wf.state(e.to_state)) is not None and s.category == "closed"), None)
    started = started or (stamps[0] if stamps else None)
    return {
        "total_ms": total, "avg_ms": round(total / len(durations)) if durations else None,
        "unknown": len(executed) - len(durations), "started_at": _iso(started), "finished_at": _iso(finished),
        "wall_ms": round((stamps[-1] - stamps[0]).total_seconds() * 1000) if len(stamps) > 1 else None,
    }


def _defects(db: Session, project: Project, rows: list[tuple[TestRecord, Item]]) -> dict[str, Any]:
    if not project.model.semantics.defect_type or not any(r.defect_id for r, _ in rows):
        return {"count": 0, "open_count": 0, "items": []}
    by_defect: dict[Any, list[str]] = defaultdict(list)
    for r, tc in rows:
        if r.defect_id:
            by_defect[r.defect_id].append(tc.key)
    items = db.execute(select(Item).where(Item.id.in_(by_defect), Item.deleted_at.is_(None),
                                          Item.project_id == project.id)
                       .order_by(Item.type_key, Item.seq)).scalars().all()
    out = []
    for d in items:
        st = state_def(project, d)
        out.append({"key": d.key, "title": d.title, "state": d.state, "state_label": st.label if st else d.state,
                    "open": not (st and st.category in CLOSED_DEFECT), "records": by_defect[d.id]})
    return {"count": len(out), "open_count": sum(1 for d in out if d["open"]), "items": out}


def coverage(db: Session, project: Project, run: Item, rows: list[tuple[TestRecord, Item]],
             limit: int | None = MAX_COVERAGE_ROWS, *, viewer: Viewer) -> dict[str, Any]:
    """The verified targets (requirements …) of the run's test cases: the status in this run and the overall status
    now (:func:`verification_status`, which reads current versions and links). A target of another project (a
    cross-project ``verifies`` link) is listed with its ``project`` when ``viewer`` can read that project; otherwise it
    is only counted (``hidden_targets``) and still makes its test case "with a verifies link"."""
    types = service._verification_link_types(project)
    live = [(r, tc) for r, tc in rows if tc.deleted_at is None]
    cases = {tc.id: tc for _, tc in live}
    result_of = {tc.id: r.result for r, tc in live}
    linked: dict[Any, tuple[Item, list[Item]]] = {}
    with_links: set[Any] = set()
    hidden_targets: set[Any] = set()
    if types and cases:
        found = db.execute(
            select(Link.source_id, Item).join(Item, Item.id == Link.target_id)
            .where(Link.source_id.in_(cases), Link.type_key.in_(types), Link.deleted_at.is_(None),
                   Item.deleted_at.is_(None))
            .order_by(Item.type_key, Item.seq)).all()
        for src_id, target in found:
            with_links.add(src_id)
            if not may_read(db, viewer, target.project_id, project):
                hidden_targets.add(target.id)
                continue
            linked.setdefault(target.id, (target, []))[1].append(cases[src_id])
    run_status: dict[Any, str] = {}
    for tid, (_, covering) in linked.items():
        results = [result_of[c.id] for c in covering]
        run_status[tid] = ("failed" if any(x in ("failed", "blocked") for x in results)
                           else "not_run" if any(x in ("not_run", "skipped") for x in results) else "passed")
    variant = run.fields.get("variant") or None
    overall = (service.verification_status(db, project, [t for t, _ in linked.values()], variant, viewer=viewer)
               if linked else {})
    totals = {"passed": 0, "failed": 0, "not_run": 0}
    for s in run_status.values():
        totals[s] += 1
    overall_totals = {"passed": 0, "retest": 0, "failed": 0, "not_run": 0}
    for entry in overall.values():
        overall_totals[entry["status"]] = overall_totals.get(entry["status"], 0) + 1
    keys = project_keys(db, {t.project_id for t, _ in linked.values()})
    table = [{"key": t.key, "title": t.title, "run_status": run_status[tid], "overall": overall[tid]["status"],
              "cases": [c.key for c in sorted(covering, key=lambda c: (c.type_key, c.seq))],
              **({"project": keys.get(t.project_id, "")} if t.project_id != project.id else {})}
             for tid, (t, covering) in linked.items()]
    return {"targets": len(linked), "hidden_targets": len(hidden_targets), "run_status": totals,
            "overall": overall_totals,
            "cases_without_verifies": sum(1 for c in cases if c not in with_links),
            "rows": table if limit is None else table[:limit]}


def run_summary(db: Session, project: Project, run: Item, *, coverage_limit: int | None = MAX_COVERAGE_ROWS,
                viewer: Viewer) -> dict[str, Any]:
    """Everything the run's overview shows, from a handful of queries (definitions: docs/12)."""
    rows = service.records_of(db, run)
    records = [r for r, _ in rows]
    users = UserDirectory(db)
    users.preload({r.executed_by for r in records})
    total = len(records)
    results = {k: 0 for k in RESULTS}
    for r in records:
        results[r.result] = results.get(r.result, 0) + 1
    executed = total - results["not_run"]
    verdicts = results["passed"] + results["failed"] + results["blocked"]
    outdated = [(r, tc) for r, tc in rows if service.is_fixed(r) and r.test_case_version_no < tc.version_no]
    per_tester: dict[Any, dict[str, Any]] = {}
    for r in records:
        if r.executed_at is None:
            continue
        t = per_tester.setdefault(r.executed_by, {"executed": 0, "passed": 0, "failed": 0, "blocked": 0,
                                                  "skipped": 0, "duration_ms": 0})
        t["executed"] += 1
        if r.result in t:
            t[r.result] += 1
        t["duration_ms"] += r.duration_ms or 0
    testers = sorted(({"user": (u.model_dump(mode="json") if (u := users.ref(uid)) else None), **t}
                      for uid, t in per_tester.items()), key=lambda t: -t["executed"])
    groups: dict[tuple, int] = defaultdict(int)
    for r in records:
        groups[(r.source, r.source_item_id, r.baseline_id, r.pinned)] += 1
    from almlight.modules.baselines.models import Baseline

    docs = {i.id: i for i in db.execute(select(Item).where(
        Item.id.in_({k[1] for k in groups if k[1]}), Item.project_id == project.id)).scalars()} \
        if any(k[1] for k in groups) else {}
    bases = {b.id: b for b in db.execute(select(Baseline).where(
        Baseline.id.in_({k[2] for k in groups if k[2]}), Baseline.project_id == project.id)).scalars()} \
        if any(k[2] for k in groups) else {}
    sources = [{"source": s,
                "document": {"key": docs[d].key, "title": docs[d].title} if d in docs and s in DOCUMENT_SOURCES
                else None,
                "origin": {"key": docs[d].key, "title": docs[d].title} if d in docs and s == "run" else None,
                "baseline": {"id": str(bases[b].id), "name": bases[b].name, "created_at": _iso(bases[b].created_at)}
                if b in bases else None, "count": n, "pinned": pinned}
               for (s, d, b, pinned), n in sorted(groups.items(), key=lambda kv: -kv[1])]
    return {
        "run": run_block(db, project, run, users),
        "progress": {"total": total, "executed": executed, "pct": pct(executed, total)},
        "results": results,
        "pass_rate_pct": pct(results["passed"], verdicts) if verdicts else None,
        "passed_of_total_pct": pct(results["passed"], total),
        "failed": results["failed"], "blocked": results["blocked"],
        "defects": _defects(db, project, rows),
        "outdated": len(outdated), "outdated_pinned": sum(1 for r, _ in outdated if r.pinned),
        "deleted_cases": sum(1 for _, tc in rows if tc.deleted_at is not None),
        "pinned": sum(1 for r in records if r.pinned),
        "time": _time(db, project, run, rows),
        "testers": testers, "sources": sources,
        "coverage": coverage(db, project, run, rows, coverage_limit, viewer=viewer),
        "generated_at": utcnow().isoformat(),
    }


def runs_list(db: Session, project: Project, user: User, *, states: list[str] | None, q: str | None,
              variant: str | None, template: str | None, limit: int, offset: int) -> dict[str, Any]:
    """The runs of the project with their progress (one grouped query for the whole page)."""
    run_type = project.model.semantics.test_run_type
    if not run_type or project.model.item_type(run_type) is None:
        return {"items": [], "total": 0, "limit": limit, "offset": offset}
    conditions: list[Any] = []
    if template:
        link = project.model.semantics.test_run_template_link
        conditions.append(item_query.Condition(field=f"link.{link}.out", op="in", values=[template]))
    runs, total = items_svc.query_items(db, project, items_svc.ItemQuery(
        q=q or None, types=[run_type], states=states or None, field_filters={"variant": variant} if variant else None,
        conditions=conditions or None, sort="-updated", limit=limit, offset=offset, user_id=user.id), max_limit=200)
    ids = [r.id for r in runs]
    counts: dict[Any, dict[str, int]] = defaultdict(lambda: {k: 0 for k in RESULTS})
    if ids:
        for rid, result, n in db.execute(select(TestRecord.run_id, TestRecord.result, func.count())
                                         .where(TestRecord.run_id.in_(ids)).group_by(TestRecord.run_id,
                                                                                    TestRecord.result)).all():
            counts[rid][result] = n
    templates = template_of(db, project, ids)
    items = []
    for r in runs:
        c = counts[r.id]
        total_r = sum(c.values())
        executed = total_r - c["not_run"]
        st = state_def(project, r)
        tpl = templates.get(r.id)
        items.append({
            "key": r.key, "title": r.title, "state": r.state, "state_label": st.label if st else r.state,
            "run_kind": r.fields.get("run_kind"), "build": r.fields.get("build"),
            "environment": r.fields.get("environment"), "variant": r.fields.get("variant"),
            "template": {"key": tpl.key, "title": tpl.title} if tpl else None, "total": total_r,
            "executed": executed, "passed": c["passed"], "failed": c["failed"], "blocked": c["blocked"],
            "skipped": c["skipped"], "pct": pct(executed, total_r), "updated_at": _iso(r.updated_at),
        })
    return {"items": items, "total": total, "limit": limit, "offset": offset}
