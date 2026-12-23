"""Turn a parsed CI report into a test run: the one importer behind every result format (docs/09 section 9.3).

This is the former ``service.import_junit`` after the parsing step, behaviour unchanged: results are matched to test
cases through :class:`service._CaseIndex` (automation id ``classname.name``, then ``name``, then an item key in the
name, the class name or the report's hints), several cases for one test case keep the most severe result, the run
is created, filled and (unless a record is not-run) completed, and one ``testrun.imported`` audit entry is written.

With ``dry_run`` the same matching runs and reports what would happen, and nothing is written: no run, no records,
no audit entry.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy.orm import Session

from almlight.core.db import utcnow
from almlight.core.errors import ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.identity.models import User
from almlight.modules.items import service as items_svc
from almlight.modules.items.fields import normalize_fields
from almlight.modules.items.models import Item
from almlight.modules.projects.models import Project
from almlight.modules.verification import selection, service
from almlight.modules.verification.ci import ParsedReport, label_for
from almlight.modules.verification.ci.model import MAX_DURATION_MS, MAX_MESSAGE

# When several cases map to one test case the most severe one wins ("not run" carries no verdict at all);
# for equal results the first one is kept.
SEVERITY = {"not_run": 0, "passed": 1, "skipped": 2, "blocked": 3, "failed": 4}
MAX_PROPERTY = 200  # longer property values are not adopted (never truncated)
MAX_UNMATCHED = 1000  # entries returned to the caller (the audit entry keeps 200)
MAX_NAME = 200  # characters of one reported unmatched / ambiguous entry
MAX_PREVIEW = 500  # entries of a dry run's preview


def adopted_properties(db: Session, project: Project, props: dict[str, str]) -> dict[str, str]:
    """Run fields taken from the report's properties, never anything that could fail the import.

    Only fields that the test run type defines and whose value validates are adopted. ``variant`` is adopted only from
    files exported by this application (they carry the ``run`` property) and only if it is the key of a variant of
    this project: a foreign CI file's "variant" is not a variant key and would hide the run from the variant views.
    """
    run_type = project.model.item_type(project.model.semantics.test_run_type)
    out: dict[str, str] = {}
    for key in ("build", "environment", "variant"):
        if key not in props or run_type is None or run_type.field(key) is None:
            continue
        if len(props[key]) > MAX_PROPERTY:
            continue
        if key == "variant" and ("run" not in props or not service._is_variant(db, project, props[key])):
            continue
        try:
            normalize_fields(db, [run_type.field(key)], {key: props[key]})
        except ValidationFailed:
            continue
        out[key] = props[key]
    return out


def import_results(
    db: Session, project: Project, actor: User | None, report: ParsedReport, *, title: str | None = None,
    environment: str | None = None, build: str | None = None, variant: str | None = None, dry_run: bool = False,
    source: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Create a test run from a parsed report (or, with ``dry_run``, say what would be created).

    Test cases are matched by their ``automation_id`` field (``classname.name`` or ``name``, compared without
    surrounding blanks), by an item key contained in the test name, e.g. ``test_TC-12_pressure_range``, or by a key
    in the report's hints (tags).

    An automation id used by several test cases is ambiguous and ignored for matching: such a result goes to the key
    in the name, or ends up unmatched (it never falls back to a shorter id). A case without a duration has an unknown
    duration (None).

    ``build``, ``environment`` and ``variant`` default to the report's properties where the run type has the field and
    the value is valid (see :func:`adopted_properties`); explicit arguments win. Several cases for one test case:
    failed > blocked > skipped > passed > not run. Messages are capped at 2000 characters.

    Returns ``run`` (the item; ``None`` on a dry run), ``matched``, ``unmatched``, ``unmatched_total``, ``summary``,
    ``ambiguous``, ``ignored``, ``cases`` (parsed) and ``preview`` (dry run only).
    """
    sem = project.model.semantics
    run_type = project.model.item_type(sem.test_run_type) if sem.test_run_type else None
    if run_type is None:
        raise ValidationFailed("This project has no test run item type")
    adopted = adopted_properties(db, project, report.properties)
    environment = environment or adopted.get("environment")
    variant = variant or adopted.get("variant")
    build = build or adopted.get("build")
    index = service._CaseIndex.load(db, project)

    run_title = title or f"CI run {build or utcnow().strftime('%Y-%m-%d %H:%M')}"
    run_fields = {k: v for k, v in {"environment": environment, "build": build, "variant": variant}.items() if v}
    run: Item | None = None
    if dry_run:  # the checks creating the run would make, without creating it
        items_svc._clean_title(run_title)
        normalize_fields(db, run_type.fields, run_fields, apply_defaults=True)
    else:
        run = items_svc.create_item(db, project, actor, type_key=sem.test_run_type, title=run_title, fields=run_fields,
                                    change_note=f"Imported from {label_for(report.format)}")
    matched: dict[uuid.UUID, tuple[Item, str, int | None, str | None, str]] = {}
    unmatched: list[str] = []
    hit_ambiguous: set[str] = set()
    for case in report.cases:
        qualified = f"{case.classname}.{case.name}" if case.classname else None
        shown = (qualified or case.name or (case.ids[0] if case.ids else ""))[:MAX_NAME]
        tc, amb_id = index.resolve(case.classname, case.name, ids=case.ids, hints=case.hints)
        if tc is None:
            if amb_id:  # reported only if the key in the name did not rescue the case
                hit_ambiguous.add(amb_id)
            unmatched.append(shown)
            continue
        result = case.result
        duration = None if result == "not_run" else case.duration_ms
        if duration is not None and not 0 <= duration <= MAX_DURATION_MS:
            duration = None
        message = case.message[:MAX_MESSAGE] if case.message else None
        prev = matched.get(tc.id)
        if prev is None or SEVERITY[result] > SEVERITY[prev[1]]:
            matched[tc.id] = (tc, result, duration, message, shown)
    selection.ensure_capacity(db, None, len(matched))  # the one limit every writer of records keeps
    summary: dict[str, int] = defaultdict(int)
    for _, result, _, _, _ in matched.values():
        summary[result] += 1
    ambiguous = sorted(a[:MAX_NAME] for a in hit_ambiguous)[:200]
    out: dict[str, Any] = {"run": run, "cases": len(report.cases), "matched": len(matched),
                           "unmatched": unmatched[:MAX_UNMATCHED], "unmatched_total": len(unmatched),
                           "summary": dict(summary), "ambiguous": ambiguous, "ignored": dict(report.ignored),
                           "preview": None}
    if run is None:
        out["preview"] = [{"name": shown, "test_case": tc.key, "result": result}
                          for tc, result, _, _, shown in list(matched.values())[:MAX_PREVIEW]]
        return out
    now = utcnow()
    for tc, result, duration, message, _ in matched.values():
        executed = result != "not_run"  # a not-run record is exactly what add_test_cases creates
        db.add(service.new_record(run, tc, source="import", result=result, comment=message, duration_ms=duration,
                                  executed_by=actor.id if actor and executed else None,
                                  executed_at=now if executed else None))
    db.flush()
    if not any(r == "not_run" for _, r, _, _, _ in matched.values()):
        service._auto_close(db, project, actor, run)  # a run with unexecuted records is not finished: leave it as it is
    details: dict[str, Any] = {"format": report.format, "summary": dict(summary), "unmatched": unmatched[:200],
                               "unmatched_total": len(unmatched), "ambiguous_automation_ids": ambiguous}
    if report.ignored:
        details["ignored"] = dict(report.ignored)
    if source:  # the file the results came from: its name and SHA-256 (evidence of what was imported)
        details.update(source)
    audit.record(db, actor=actor, action="testrun.imported", entity_type="item", entity_id=run.id,
                 project_id=project.id, summary=f"Imported {len(matched)} result(s) into {run.key}",
                 details=details, related_ids=[run.id])
    return out
