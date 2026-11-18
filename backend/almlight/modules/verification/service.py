"""Verification: test runs and records, CI result import, verification status, coverage and maturity.

Verification status of a requirement or element (from its incoming ``verifies`` links):
  * ``passed``  — every verifying test case passed in its latest execution, on its current version,
                  and no verifies-link is suspect
  * ``retest``  — results exist but are outdated (test case changed, or the verified item changed)
  * ``failed``  — at least one latest result failed or is blocked
  * ``not_run`` — test cases exist but have never been executed
  * ``none``    — no test case verifies the item

"Latest" prefers the most recent result on the test case's current version; a later result on an older version (for
instance a run frozen on a baseline) only counts when no result on the current version exists.

A record executes one version of its test case: the ``pinned`` version (selected from a baseline, or frozen on
request), else the version of its first result, else — while it has no result — the head (docs/12, ADR-0037).
Records are added through :mod:`almlight.modules.verification.selection`.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict, deque
from collections.abc import Iterable
from datetime import UTC
from typing import Any
from xml.etree import ElementTree as ET

from defusedxml import ElementTree as SafeET
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from almlight.core.db import utcnow
from almlight.core.errors import Conflict, NotFound, ValidationFailed
from almlight.core.schemas import UserDirectory
from almlight.modules.audit import service as audit
from almlight.modules.baselines.models import Baseline
from almlight.modules.identity.models import User
from almlight.modules.items import service as items_svc
from almlight.modules.items.fields import normalize_fields
from almlight.modules.items.lifecycle import ensure_editable, state_def
from almlight.modules.items.models import Item, ItemVersion
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project
from almlight.modules.verification.models import RESULTS, SOURCES, TestRecord
from almlight.modules.workflow.models import WorkflowEvent

_UNSET: Any = object()


def _verification_link_types(project: Project) -> list[str]:
    key = project.model.semantics.verifies_link
    return [key] if project.model.link_type(key) else []


def require_run(db: Session, project: Project, key: str) -> Item:
    """The test run with this key in this project — any other item (or another project's) is "not found"."""
    item = items_svc.get_item(db, project, key)
    run_type = project.model.semantics.test_run_type
    if not run_type or item.type_key != run_type:
        raise NotFound(f"Item '{item.key}' is not a test run")
    return item


def records_of(db: Session, run: Item) -> list[tuple[TestRecord, Item]]:
    """The records of a run with their test case (deleted cases included), in the order of the selection: by
    ``position`` where the case came from a document, then by item sequence."""
    rows = db.execute(
        select(TestRecord, Item).join(Item, Item.id == TestRecord.test_case_id)
        .where(TestRecord.run_id == run.id, Item.project_id == run.project_id)
        .order_by(TestRecord.position.nulls_last(), Item.seq)
    ).all()
    return [(r, tc) for r, tc in rows]


def new_record(
    run: Item, tc: Item, *, version_no: int | None = None, revision: str | None = None, source: str = "manual",
    source_item_id: uuid.UUID | None = None, baseline_id: uuid.UUID | None = None, pinned: bool = False,
    position: int | None = None, **result_fields: Any,
) -> TestRecord:
    """The one way to create a record, so that every writer fills the provenance columns the same way.

    The version defaults to the head of the test case. Invariant: a record selected from a baseline is pinned and names
    the baseline.
    """
    if source not in SOURCES:
        raise ValueError(f"unknown record source '{source}'")
    if source == "baseline" and (baseline_id is None or not pinned):
        raise ValueError("a record selected from a baseline is pinned and names the baseline")
    return TestRecord(
        run_id=run.id, test_case_id=tc.id,
        test_case_version_no=version_no if version_no is not None else tc.version_no,
        test_case_revision=revision if revision is not None else tc.revision,
        result=result_fields.pop("result", "not_run"), source=source, source_item_id=source_item_id,
        baseline_id=baseline_id, pinned=pinned, position=position, **result_fields,
    )


def add_test_cases(db: Session, project: Project, actor: User, run: Item, test_cases: list[Item]) -> int:
    """Add test cases by key (at their current version); cases already in the run are skipped. Returns the number
    added."""
    from almlight.modules.verification import selection
    from almlight.modules.verification.schemas import SelectionIn

    # the id is the identity: a key is not unique across projects
    ids = list(dict.fromkeys(str(tc.id) for tc in test_cases))
    if not ids:
        ensure_editable(project, run)
        return 0
    return selection.apply(db, project, actor, run, SelectionIn(source="keys", keys=ids)).added


def _has_step_content(record: TestRecord) -> bool:
    return any(isinstance(s, dict) and (s.get("result", "not_run") != "not_run" or s.get("actual") or s.get("comment"))
               for s in (record.step_results or []))


def is_fixed(record: TestRecord) -> bool:
    """The record executes a fixed version: it is pinned, or it carries evidence (a result, saved step results, a
    comment, a duration or a defect — see ``has_evidence``); otherwise it follows the head."""
    return record.pinned or has_evidence(record)


def has_evidence(record: TestRecord) -> bool:
    """A result, step results, a comment, a duration or a defect: what must not silently disappear from a run."""
    return bool(record.executed_at or record.result != "not_run" or record.defect_id or record.comment
                or record.duration_ms is not None or _has_step_content(record))


def versions_for(db: Session, records: Iterable[TestRecord]) -> dict[tuple[uuid.UUID, int], ItemVersion]:
    """The executed / pinned versions of the records that fix one, loaded in a few queries (no N+1)."""
    pairs = list({(r.test_case_id, r.test_case_version_no) for r in records if is_fixed(r)})
    out: dict[tuple[uuid.UUID, int], ItemVersion] = {}
    for i in range(0, len(pairs), 1000):
        chunk = pairs[i:i + 1000]
        for v in db.execute(select(ItemVersion).where(tuple_(ItemVersion.item_id, ItemVersion.version_no).in_(chunk))
                            ).scalars():
            out[(v.item_id, v.version_no)] = v
    return out


def _version_of(db: Session, record: TestRecord, versions: dict[tuple[uuid.UUID, int], ItemVersion] | None
                ) -> ItemVersion | None:
    if not is_fixed(record):
        return None
    if versions is not None:
        return versions.get((record.test_case_id, record.test_case_version_no))
    return db.execute(select(ItemVersion).where(ItemVersion.item_id == record.test_case_id,
                                                ItemVersion.version_no == record.test_case_version_no)).scalar()


def steps_of(db: Session, project: Project, record: TestRecord, tc: Item,
             versions: dict[tuple[uuid.UUID, int], ItemVersion] | None = None) -> list[dict[str, str]]:
    """Steps of the version the record executes: the pinned or executed version, else the current one."""
    key = project.model.semantics.test_steps_field
    v = _version_of(db, record, versions)
    if v is None:
        return list(tc.fields.get(key) or []) if not is_fixed(record) else []
    return list((v.fields or {}).get(key) or [])


def version_label_of(record: TestRecord, tc: Item, versions: dict[tuple[uuid.UUID, int], ItemVersion] | None) -> str:
    """``B.2`` — the version the record executes (the head for a record that follows it)."""
    if not is_fixed(record):
        return tc.version_label
    v = (versions or {}).get((record.test_case_id, record.test_case_version_no))
    return v.version_label if v else record.test_case_revision


def _user_dict(users: UserDirectory, user_id: uuid.UUID | None) -> dict[str, Any] | None:
    ref = users.ref(user_id)
    return ref.model_dump(mode="json") if ref else None


def records_view(db: Session, project: Project, run: Item) -> list[dict[str, Any]]:
    """The records of a run as the API shows them (one batch of queries, whatever the number of records)."""
    rows = records_of(db, run)
    records = [r for r, _ in rows]
    versions = versions_for(db, records)
    users = UserDirectory(db)
    users.preload({r.executed_by for r in records})
    defect_ids = {r.defect_id for r in records if r.defect_id}
    defects = dict(db.execute(select(Item.id, Item.key).where(
        Item.id.in_(defect_ids), Item.project_id == project.id)).all()) if defect_ids else {}
    baseline_ids = {r.baseline_id for r in records if r.baseline_id}
    baselines = {b.id: b for b in db.execute(select(Baseline).where(
        Baseline.id.in_(baseline_ids), Baseline.project_id == project.id)).scalars()} if baseline_ids else {}
    source_ids = {r.source_item_id for r in records if r.source_item_id}
    sources = {i.id: i for i in db.execute(select(Item).where(
        Item.id.in_(source_ids), Item.project_id == project.id)).scalars()} if source_ids else {}
    out = []
    for r, tc in rows:
        fixed = is_fixed(r)
        version_no = r.test_case_version_no if fixed else tc.version_no
        v = versions.get((r.test_case_id, r.test_case_version_no)) if fixed else None
        base = baselines.get(r.baseline_id) if r.baseline_id else None
        doc = sources.get(r.source_item_id) if r.source_item_id else None
        out.append({
            "id": str(r.id), "position": r.position, "test_case": tc.key, "title": tc.title, "type": tc.type_key,
            "test_level": tc.fields.get("test_level"), "result": r.result, "comment": r.comment,
            "tested_version": (v.revision if v else r.test_case_revision) if fixed else tc.revision,
            "tested_version_no": version_no, "tested_version_label": version_label_of(r, tc, versions),
            "current_version": tc.version_label, "current_version_no": tc.version_no,
            "outdated": fixed and r.test_case_version_no < tc.version_no, "pinned": r.pinned,
            "follows_current": not fixed, "source": r.source,
            "baseline": {"id": str(base.id), "name": base.name} if base else None,
            "document": {"key": doc.key, "title": doc.title} if doc else None, "deleted": tc.deleted_at is not None,
            "duration_ms": r.duration_ms, "executed_by": _user_dict(users, r.executed_by),
            "executed_at": r.executed_at.isoformat() if r.executed_at else None,
            "steps": steps_of(db, project, r, tc, versions), "step_results": r.step_results or [],
            "defect": defects.get(r.defect_id),
        })
    return out


def remove_records(db: Session, project: Project, actor: User, run: Item, record_ids: list[uuid.UUID]
                   ) -> tuple[int, list[dict[str, str]]]:
    """Remove records that carry no evidence. Records with a result, step results or a defect are refused (reset them
    to ``not_run`` first, or open a new run); so are ids that are not records of this run. Returns
    ``(removed, refused)``."""
    items_svc.lock_item(db, run)  # lock first, then check: a concurrent "complete" is seen
    ensure_editable(project, run)
    ids = list(dict.fromkeys(record_ids))
    found = {r.id: (r, tc) for r, tc in db.execute(
        select(TestRecord, Item).join(Item, Item.id == TestRecord.test_case_id)
        .where(TestRecord.run_id == run.id, TestRecord.id.in_(ids), Item.project_id == project.id)).all()
        } if ids else {}
    removed: list[Item] = []
    refused: list[dict[str, str]] = []
    for rid in ids:
        if rid not in found:
            refused.append({"id": str(rid), "reason": "not_found"})
        elif has_evidence(found[rid][0]):
            refused.append({"id": str(rid), "reason": "has_result"})
        else:
            db.delete(found[rid][0])
            removed.append(found[rid][1])
    if removed:
        db.flush()
        audit.record(db, actor=actor, action="testrun.cases_removed", entity_type="item", entity_id=run.id,
                     project_id=project.id, summary=f"Removed {len(removed)} test case(s) from {run.key}",
                     details={"removed": [tc.key for tc in removed][:200], "refused": len(refused)},
                     related_ids=[run.id, *[tc.id for tc in removed][:200]])
    return len(removed), refused


def derive_result(step_results: list[dict[str, Any]]) -> str:
    results = [s.get("result", "not_run") for s in step_results]
    if any(r == "failed" for r in results):
        return "failed"
    if any(r == "blocked" for r in results):
        return "blocked"
    if results and all(r in ("passed", "skipped") for r in results) and "passed" in results:
        return "passed"
    if results and all(r == "skipped" for r in results):
        return "skipped"
    return "not_run"


def _text(value: Any) -> str:
    """User text for the database: PostgreSQL cannot store NUL in text or JSON."""
    return str(value or "").replace("\x00", "")


def _clean_steps(step_results: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    out = []
    for i in range(count):
        s = step_results[i] if i < len(step_results) and isinstance(step_results[i], dict) else {}
        r = s.get("result") or "not_run"
        if r not in RESULTS:
            raise ValidationFailed(f"step {i + 1}: result must be one of {RESULTS}")
        out.append({"result": r, "actual": _text(s.get("actual"))[:5000], "comment": _text(s.get("comment"))[:2000]})
    return out


_AUDIT_STEPS = 50  # step results of the previous state kept in an audit entry
_AUDIT_COMMENT = 500  # characters of a comment kept in the audit entry (the record holds the whole text)


def _case_of(db: Session, project: Project, record: TestRecord) -> Item:
    """The record's test case — in this project, whatever a record row might say."""
    tc = db.get(Item, record.test_case_id)
    if tc is None or tc.project_id != project.id:
        raise NotFound("Test record not found")
    return tc


def _record_in_run(db: Session, run: Item, record_id: uuid.UUID) -> TestRecord:
    record = db.get(TestRecord, record_id)
    if record is None or record.run_id != run.id:
        raise NotFound("Test record not found")
    return record


def set_result(
    db: Session, project: Project, actor: User | None, run: Item, record_id: uuid.UUID, *, result: str | None = None,
    comment: Any = _UNSET, duration_ms: Any = _UNSET, defect: Any = _UNSET,
    step_results: list[dict[str, Any]] | None = None,
) -> TestRecord:
    """Record the outcome of one test case. Only what is given changes: ``comment``, ``duration_ms`` and ``defect``
    keep their value unless passed (``None`` clears), ``result`` unchanged if omitted without step results.

    Step results are validated against the steps of the version the record executes. A record that follows the head
    (no result yet, not pinned) moves to the head's version; a pinned record, and one that already has a result, keep
    the version they execute.
    """
    items_svc.lock_item(db, run)  # lock first, then check: a concurrent "complete" is seen
    ensure_editable(project, run)
    record = _record_in_run(db, run, record_id)
    tc = _case_of(db, project, record)
    if defect is not _UNSET and defect is not None and defect.type_key != project.model.semantics.defect_type:
        raise ValidationFailed(f"{defect.key} is not a defect (problem report)")
    previous = {"result": record.result, "executed_by": str(record.executed_by) if record.executed_by else None,
                "executed_at": record.executed_at.isoformat() if record.executed_at else None,
                "version_no": record.test_case_version_no}
    if step_results is not None:  # step results are evidence: what they replace is kept in the audit entry
        old = record.step_results or []
        previous["step_results"] = {"count": len(old), "first": [
            {"result": s.get("result"), "actual": str(s.get("actual") or "")[:200],
             "comment": str(s.get("comment") or "")[:200]} for s in old[:_AUDIT_STEPS] if isinstance(s, dict)]}
    if not is_fixed(record):
        record.test_case_version_no, record.test_case_revision = tc.version_no, tc.revision
    if step_results is not None:
        # only an explicit empty list clears them (and lets a record without result follow the head again)
        record.step_results = (_clean_steps(step_results, len(steps_of(db, project, record, tc)))
                               if step_results else None)
    if not result or result == "auto":
        if step_results:  # derived from the steps given; clearing them ([]) leaves an existing result as it is
            result = derive_result(record.step_results or [])
        elif result == "auto":
            raise ValidationFailed(f"result must be one of {RESULTS}")
        else:
            result = None
    if result is not None:
        if result not in RESULTS:
            raise ValidationFailed(f"result must be one of {RESULTS}")
        record.result = result
        record.executed_by = actor.id if actor else None
        record.executed_at = utcnow() if result != "not_run" else None
    if comment is not _UNSET:
        record.comment = _text(comment) if comment is not None else None
    if duration_ms is not _UNSET:
        record.duration_ms = duration_ms
    if defect is not _UNSET:
        record.defect_id = defect.id if defect else None
    label = version_label_of(record, tc, versions_for(db, [record]))
    audit.record(db, actor=actor, action="testrun.result", entity_type="item", entity_id=run.id,
                 project_id=project.id, summary=f"{run.key}: {tc.key} {label} -> {record.result}",
                 details={"comment": (record.comment or "")[:_AUDIT_COMMENT] or None,
                          "steps": [s.get("result") for s in record.step_results or []], "previous": previous},
                 related_ids=[run.id, tc.id])
    return record


def raise_defect(db: Session, project: Project, actor: User, run: Item, record_id: uuid.UUID, *,
                 title: str | None = None, description: str | None = None, step: int | None = None) -> Item:
    """Create a problem report for a failed test record and link it (Polarion/Teamcenter "create defect")."""
    items_svc.lock_item(db, run)
    ensure_editable(project, run)  # a completed or aborted run keeps its results: no new defect either
    record = _record_in_run(db, run, record_id)
    tc = _case_of(db, project, record)
    if record.defect_id is not None:
        existing = db.get(Item, record.defect_id)
        if existing is not None and existing.deleted_at is None:
            raise Conflict(f"{tc.key} in {run.key} already has defect {existing.key}", {"defect": existing.key})
    defect_type = project.model.semantics.defect_type
    if not defect_type or project.model.item_type(defect_type) is None:
        raise ValidationFailed("The information model has no defect (problem report) type")
    versions = versions_for(db, [record])
    steps = steps_of(db, project, record, tc, versions)
    lines = [f"Found in test run {run.key} executing {tc.key} {version_label_of(record, tc, versions)}: {tc.title}."]
    if step is not None and 0 < step <= len(steps):
        st = steps[step - 1]
        actual = ((record.step_results or [{}] * step)[step - 1] or {}).get("actual", "")
        lines += [f"Step {step}: {st.get('step', '')}", f"Expected: {st.get('expected', '')}",
                  f"Actual: {actual or '—'}"]
    if description:
        lines.append(description)
    t = project.model.item_type(defect_type)
    fields = {}
    if t.field("found_in"):
        fields["found_in"] = run.key
    defect = items_svc.create_item(db, project, actor, type_key=defect_type,
                                   title=title or f"{tc.key} failed in {run.key}" + (f" (step {step})" if step else ""),
                                   description="\n\n".join(lines), fields=fields)
    from almlight.modules.links import service as links_svc

    for lt in ("relates_to",):
        if project.model.link_type(lt) and project.model.link_type(lt).allows(defect.type_key, tc.type_key):
            links_svc.create_link(db, project, actor, type_key=lt, source=defect, target=tc)
    record.defect_id = defect.id
    return defect


# --- CI import ------------------------------------------------------------------------------

_KEY_IN_NAME = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{0,7}-\d+)(?![0-9])")
# When several JUnit cases map to one test case the most severe one wins ("not run" carries no verdict at all);
# for equal results the first one is kept.
_SEVERITY = {"not_run": 0, "passed": 1, "skipped": 2, "blocked": 3, "failed": 4}
_MAX_MESSAGE = 2000  # imported failure / skip messages: protects against huge foreign stack traces
_MAX_DURATION_MS = 2**31 - 1  # test_records.duration_ms is a 32-bit integer
_MAX_PROPERTY = 200  # longer property values are not adopted (never truncated)
_MAX_UNMATCHED = 1000  # entries returned to the caller (the audit entry keeps 200)
_MAX_NAME = 200  # characters of one reported unmatched / ambiguous entry


def _suite_properties(root: Any) -> dict[str, str]:
    """``<property>`` values of ``<testsuites>`` and its first ``<testsuite>`` (the latter wins)."""
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    found: dict[str, str] = {}
    for node in (root, suite):
        if node is None:
            continue
        for prop in node.findall("properties/property"):
            value = (prop.get("value") if prop.get("value") is not None else prop.text) or ""
            if prop.get("name") and value.strip():
                found[prop.get("name")] = value.strip()
    return found


def _is_variant(db: Session, project: Project, key: str) -> bool:
    from almlight.modules.variants.service import _types_with_field  # local: variants is a sibling module

    types = _types_with_field(project, "selection")
    return bool(types) and db.execute(
        select(Item.id).where(Item.project_id == project.id, Item.key == key, Item.type_key.in_(types),
                              Item.deleted_at.is_(None)).limit(1)).first() is not None


def _adopted_properties(db: Session, project: Project, root: Any) -> dict[str, str]:
    """Run fields taken from the file's ``<properties>``, never anything that could fail the import.

    Only fields that the test run type defines and whose value validates are adopted. ``variant`` is adopted only from
    files exported by this application (they carry the ``run`` property) and only if it is the key of a variant of
    this project: a foreign CI file's "variant" is not a variant key and would hide the run from the variant views.
    """
    props = _suite_properties(root)
    run_type = project.model.item_type(project.model.semantics.test_run_type)
    out: dict[str, str] = {}
    for key in ("build", "environment", "variant"):
        if key not in props or run_type is None or run_type.field(key) is None:
            continue
        if len(props[key]) > _MAX_PROPERTY:
            continue
        if key == "variant" and ("run" not in props or not _is_variant(db, project, props[key])):
            continue
        try:
            normalize_fields(db, [run_type.field(key)], {key: props[key]})
        except ValidationFailed:
            continue
        out[key] = props[key]
    return out


class _CaseIndex:
    """How a JUnit ``classname`` / ``name`` pair is resolved to a test case — the one rule shared by import and export.

    Built from the live test cases of the project's test case types. Automation ids are kept as stored (exact tier)
    and without surrounding blanks (stripped tier; every write path strips, only the archive restore can store a padded
    id). An id used twice within a tier is ambiguous and matches nothing. Resolution order: ``classname.name``
    (an ambiguous qualified id never falls back to the bare name), then ``name``, then the first item key found in
    ``name`` or else in ``classname``. Attribute values are compared without surrounding blanks.
    """

    def __init__(self, tcs: list[Item]) -> None:
        self.exact: dict[str, Item] = {}
        self.stripped: dict[str, Item] = {}
        self.dup_exact: set[str] = set()
        self.dup_stripped: set[str] = set()
        for tc in tcs:
            raw = str(tc.fields.get("automation_id") or "")
            auto = raw.strip()
            if not auto:
                continue
            if raw == auto:
                if auto in self.exact:
                    self.dup_exact.add(auto)
                self.exact[auto] = tc
            if auto in self.stripped:
                self.dup_stripped.add(auto)
            self.stripped[auto] = tc
        self.by_key = {tc.key: tc for tc in tcs}

    @classmethod
    def load(cls, db: Session, project: Project) -> _CaseIndex:
        types = project.model.semantics.test_case_types
        tcs = db.execute(select(Item).where(Item.project_id == project.id, Item.type_key.in_(types),
                                            Item.deleted_at.is_(None))).scalars().all()
        return cls(list(tcs))

    def _lookup(self, candidate: str) -> tuple[Item | None, bool]:
        """The test case with this automation id (an exact match beats a stripped one); True if it is ambiguous."""
        for table, dups in ((self.exact, self.dup_exact), (self.stripped, self.dup_stripped)):
            if candidate in dups:
                return None, True
            if candidate in table:
                return table[candidate], False
        return None, False

    def resolve(self, classname: str | None, name: str | None) -> tuple[Item | None, str | None]:
        """``(test case, None)``, or ``(None, ambiguous id)`` / ``(None, None)`` if nothing matches."""
        name, classname = (name or "").strip(), (classname or "").strip()
        qualified = f"{classname}.{name}" if classname else None
        amb_id = None
        tc = None
        if qualified:
            tc, ambiguous_hit = self._lookup(qualified)
            amb_id = qualified if ambiguous_hit else None
        if tc is None and amb_id is None:
            tc, ambiguous_hit = self._lookup(name)
            amb_id = name if ambiguous_hit else None
        if tc is None:
            m = _KEY_IN_NAME.search(name) or _KEY_IN_NAME.search(classname)  # the first key only, never a later one
            tc = self.by_key.get(m.group(1)) if m else None
        return (tc, None) if tc is not None else (None, amb_id)


def import_junit(
    db: Session, project: Project, actor: User | None, xml: bytes, *, title: str | None = None,
    environment: str | None = None, build: str | None = None, variant: str | None = None,
) -> dict[str, Any]:
    """Create a test run from JUnit XML (the de-facto CI result format).

    Test cases are matched by their ``automation_id`` field (``classname.name`` or ``name``, compared without
    surrounding blanks) or by an item key contained in the test name, e.g. ``test_TC-12_pressure_range``.

    Attribute values are compared without surrounding blanks. An automation id used by several test cases is
    ambiguous and ignored for matching: such a result goes to the key in the name, or ends up unmatched (it never
    falls back to a shorter id). A case without ``time`` has an unknown duration (None).

    ``build``, ``environment`` and ``variant`` default to the suite's ``<properties>`` where the run type has the
    field and the value is valid (see :func:`_adopted_properties`); explicit arguments win.
    Result mapping: ``<failure>`` / plain ``<error>`` -> failed, ``<error type="blocked">`` -> blocked,
    ``<skipped type="not_run">`` -> a not-run record (no verdict, like a case that was added but not executed),
    other ``<skipped>`` -> skipped (its message is the comment), otherwise passed. Messages are capped at 2000
    characters. Several cases for one test case: failed > blocked > skipped > passed > not run.
    """
    try:
        root = SafeET.fromstring(xml)
    except Exception as exc:  # noqa: BLE001
        raise ValidationFailed(f"Not a valid JUnit XML file: {exc}") from None
    cases = list(root.iter("testcase"))
    if not cases:
        raise ValidationFailed("The JUnit file contains no <testcase> elements")
    sem = project.model.semantics
    if not sem.test_run_type or project.model.item_type(sem.test_run_type) is None:
        raise ValidationFailed("This project has no test run item type")
    adopted = _adopted_properties(db, project, root)
    environment = environment or adopted.get("environment")
    variant = variant or adopted.get("variant")
    build = build or adopted.get("build")
    index = _CaseIndex.load(db, project)

    run = items_svc.create_item(
        db, project, actor, type_key=sem.test_run_type,
        title=title or f"CI run {build or utcnow().strftime('%Y-%m-%d %H:%M')}",
        fields={k: v for k, v in {"environment": environment, "build": build, "variant": variant}.items() if v},
        change_note="Imported from JUnit XML",
    )
    matched: dict[uuid.UUID, tuple[Item, str, int | None, str | None]] = {}
    unmatched: list[str] = []
    hit_ambiguous: set[str] = set()
    for case in cases:
        name = (case.get("name") or "").strip()
        classname = (case.get("classname") or "").strip()
        qualified = f"{classname}.{name}" if classname else None
        tc, amb_id = index.resolve(classname, name)
        if tc is None:
            if amb_id:  # reported only if the key in the name did not rescue the case
                hit_ambiguous.add(amb_id)
            unmatched.append((qualified or name)[:_MAX_NAME])
            continue
        failure, error, skip = case.find("failure"), case.find("error"), case.find("skipped")
        message: str | None = None
        if failure is not None or error is not None:
            node = failure if failure is not None else error
            result = "blocked" if failure is None and error.get("type") == "blocked" else "failed"
            message = (node.get("message") or (node.text or "")).strip()[:_MAX_MESSAGE] or None
        elif skip is not None:
            result = "not_run" if skip.get("type") == "not_run" else "skipped"
            if result == "skipped":
                message = (skip.get("message") or (skip.text or "")).strip()[:_MAX_MESSAGE] or None
        else:
            result = "passed"
        try:
            duration = None if result == "not_run" else round(float(case.get("time")) * 1000)
        except (ValueError, OverflowError, TypeError):  # TypeError: no time attribute = unknown duration
            duration = None
        if duration is not None and not 0 <= duration <= _MAX_DURATION_MS:
            duration = None
        prev = matched.get(tc.id)
        if prev is None or _SEVERITY[result] > _SEVERITY[prev[1]]:
            matched[tc.id] = (tc, result, duration, message)
    now = utcnow()
    for tc, result, duration, message in matched.values():
        executed = result != "not_run"  # a not-run record is exactly what add_test_cases creates
        db.add(new_record(run, tc, source="import", result=result, comment=message, duration_ms=duration,
                          executed_by=actor.id if actor and executed else None, executed_at=now if executed else None))
    db.flush()
    if not any(r == "not_run" for _, r, _, _ in matched.values()):
        _auto_close(db, project, actor, run)  # a run with unexecuted records is not finished: leave it as it is
    summary = defaultdict(int)
    for _, result, _, _ in matched.values():
        summary[result] += 1
    audit.record(db, actor=actor, action="testrun.imported", entity_type="item", entity_id=run.id,
                 project_id=project.id, summary=f"Imported {len(matched)} result(s) into {run.key}",
                 details={"summary": dict(summary), "unmatched": unmatched[:200],
                          "unmatched_total": len(unmatched),
                          "ambiguous_automation_ids": sorted(a[:_MAX_NAME] for a in hit_ambiguous)[:200]},
                 related_ids=[run.id])
    return {"run": run, "matched": len(matched), "unmatched": unmatched[:_MAX_UNMATCHED],
            "unmatched_total": len(unmatched), "summary": dict(summary),
            "ambiguous": sorted(a[:_MAX_NAME] for a in hit_ambiguous)[:200]}


_XML_ILLEGAL = re.compile("[^\u0009\u000a\u000d\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _xml_text(value: Any) -> str:
    """User text for an XML attribute: characters that are illegal in XML 1.0 (control characters) are dropped."""
    return _XML_ILLEGAL.sub("", str(value))


def _junit_candidates(project: Project, tc: Item) -> list[dict[str, str]]:
    """``classname``/``name`` attributes for a test case, best first; :func:`export_junit` takes the first that
    :class:`_CaseIndex` resolves back to this very test case.

    * ``automation_id`` ``a.b.c`` -> classname ``a.b``, name ``c`` (only where import's strip and join give the id back)
    * any other ``automation_id`` (no dot, a dot at either end, blanks next to the dot) -> name = the id alone
    * the key form: classname = project key, name ``<KEY> <title>`` — import finds the item key in the name
    * the bare key as name, for titles that would confuse the key search
    """
    out: list[dict[str, str]] = []
    auto = str(tc.fields.get("automation_id") or "").strip()
    if auto:
        head, dot, tail = auto.rpartition(".")
        if dot and head and tail and head == head.strip() and tail == tail.strip():
            out.append({"classname": head, "name": tail})
        else:
            out.append({"name": auto})
    out.append({"classname": project.key, "name": f"{tc.key} {tc.title}"})
    out.append({"classname": project.key, "name": tc.key})
    return out


def _junit_names(index: _CaseIndex, project: Project, tc: Item) -> dict[str, str]:
    """The attributes that make :func:`import_junit` file the result on exactly ``tc`` — or, where that is impossible
    (deleted case, a type that is no longer a test case type, a shared id, a title with another key), on no test case at
    all (then a keyless placeholder name, verified against the index). A result is never attributed to a different
    test case."""
    fallback = None
    for cand in _junit_candidates(project, tc):
        attrs = {k: _xml_text(v) for k, v in cand.items()}  # what the importer will actually read
        found, _ = index.resolve(attrs.get("classname"), attrs["name"])
        if found is not None and found.id == tc.id:
            return attrs
        if found is None and fallback is None:
            fallback = attrs
    if fallback:
        return fallback
    # Last resort: a keyless name that is no automation id. No classname (it would be searched for keys as well); every
    # candidate is verified through the index, and the loop ends because each rejected name is a distinct existing id.
    n = 0
    while True:
        attrs = {"name": f"unmatched result {n}"}
        if index.resolve(None, attrs["name"])[0] is None:
            return attrs
        n += 1


def export_junit(db: Session, project: Project, run: Item) -> bytes:
    """Serialise a test run as JUnit XML (UTF-8, with XML declaration) — the counterpart of :func:`import_junit`.

    Result mapping (JUnit has only passed / failed / error / skipped, so ``type`` marks what it cannot express):

    ========== ===================================================================================
    passed     ``<testcase>`` without child
    failed     ``<failure message="<comment>"/>`` (no message when there is no comment)
    skipped    ``<skipped/>`` (``message`` = comment, if any)
    blocked    ``<error type="blocked" message="<comment>"/>`` (no message without comment), counted in ``errors``
    not_run    ``<skipped type="not_run" message="not run"/>`` (also any other result value not listed above)
    ========== ===================================================================================

    :func:`import_junit` reads every one of these back to the same result and comment (comments are capped at 2000
    characters on import, and control characters are dropped on export); foreign tools' plain ``<error>`` is
    ``failed`` and plain ``<skipped>`` is ``skipped``. Not carried: step results, defects, who executed when.
    All user text goes through ElementTree (escaped).
    """
    sem = project.model.semantics
    if run.type_key != sem.test_run_type:
        raise NotFound(f"Item '{run.key}' is not a test run")
    rows = records_of(db, run)  # order of the selection; import and export keep the item sequence of old runs
    failures = sum(1 for r, _ in rows if r.result == "failed")
    errors = sum(1 for r, _ in rows if r.result == "blocked")
    skipped = len(rows) - failures - errors - sum(1 for r, _ in rows if r.result == "passed")
    total_ms = sum(r.duration_ms or 0 for r, _ in rows)  # unknown durations count as nothing
    stamps = [r.executed_at for r, _ in rows if r.executed_at]
    started = (min(stamps) if stamps else run.created_at).astimezone(UTC)
    suite_name = _xml_text(f"{run.key} {run.title}")
    counts = {"tests": str(len(rows)), "failures": str(failures), "errors": str(errors), "skipped": str(skipped),
              "time": f"{total_ms / 1000:.3f}"}
    root = ET.Element("testsuites", {"name": suite_name, **counts})
    suite = ET.SubElement(root, "testsuite", {"name": suite_name, **counts,
                                              "timestamp": started.strftime("%Y-%m-%dT%H:%M:%S")})
    props = {"run": run.key, **{k: run.fields.get(k) for k in ("build", "environment", "variant")}}
    holder = ET.SubElement(suite, "properties")
    for name, value in props.items():
        if value:
            ET.SubElement(holder, "property", {"name": name, "value": _xml_text(value)})
    index = _CaseIndex.load(db, project)
    for record, tc in rows:
        attrs = _junit_names(index, project, tc)
        if record.duration_ms is not None:  # unknown stays unknown: no time attribute
            attrs["time"] = f"{record.duration_ms / 1000:.3f}"
        case = ET.SubElement(suite, "testcase", attrs)
        comment = _xml_text(record.comment or "").strip()
        if record.result == "failed":
            ET.SubElement(case, "failure", {"message": comment} if comment else {})
        elif record.result == "skipped":
            ET.SubElement(case, "skipped", {"message": comment} if comment else {})
        elif record.result == "blocked":
            ET.SubElement(case, "error", {"type": "blocked", **({"message": comment} if comment else {})})
        elif record.result != "passed":
            ET.SubElement(case, "skipped", {"type": "not_run", "message": "not run"})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _auto_close(db: Session, project: Project, actor: User | None, run: Item) -> None:
    """Walk plain transitions (no approval, signature or comment) to the first closed state, if reachable."""
    wf = project.model.workflow_for(run.type_key)
    if wf is None:
        return
    from almlight.modules.workflow.engine import _guard_failures  # local: avoid import cycle

    goal = {s.key for s in wf.states if s.category == "closed" and s.frozen}
    queue: deque[tuple[str, list]] = deque([(run.state, [])])
    seen = {run.state}
    path = None
    while queue:
        state, steps = queue.popleft()
        if state in goal and steps:
            path = steps
            break
        for t in wf.transitions:
            if state in t.from_ and t.to not in seen and not (t.approval or t.signature or t.comment_required):
                seen.add(t.to)
                queue.append((t.to, [*steps, t]))
    if not path:
        return
    for t in path:
        if any(_guard_failures(db, project, run, g) for g in t.guards):
            return
        old = run.state
        run.state = t.to
        db.add(WorkflowEvent(item_id=run.id, transition_key=t.key, from_state=old, to_state=t.to, via="transition",
                             actor_id=actor.id if actor else None, comment="Automatic (CI import)",
                             version_no=run.version_no))
        db.flush()


# --- status ---------------------------------------------------------------------------------


def pick_latest(records: Iterable[TestRecord], current_version_no: int | None) -> TestRecord | None:
    """The result that counts for a test case. ``records`` are newest first. The most recent one on the test case's
    current version wins; only if there is none, the most recent one overall (which then reads as "retest"). Without
    this rule a run frozen on an old baseline and executed later would hide a newer failure."""
    first = None
    for rec in records:
        if first is None:
            first = rec
        if current_version_no is not None and rec.test_case_version_no >= current_version_no:
            return rec
    return first


def latest_results(db: Session, project: Project, test_case_ids: list[uuid.UUID], variant: str | None = None,
                   current_versions: dict[uuid.UUID, int] | None = None) -> dict[uuid.UUID, TestRecord]:
    """The result that counts per test case, from the runs of ``project`` only (a record of another project's run
    never counts). ``current_versions`` maps a test case to its head ``version_no`` (see :func:`pick_latest`); without
    it the newest executed record wins."""
    if not test_case_ids:
        return {}
    stmt = (
        select(TestRecord, Item)
        .join(Item, Item.id == TestRecord.run_id)
        .where(TestRecord.test_case_id.in_(test_case_ids), TestRecord.result != "not_run",
               Item.deleted_at.is_(None), Item.project_id == project.id)
        .order_by(TestRecord.executed_at.desc().nulls_last())
    )
    per_case: dict[uuid.UUID, list[TestRecord]] = defaultdict(list)
    for rec, run in db.execute(stmt).all():
        if variant and run.fields.get("variant") not in (None, "", variant):
            continue
        per_case[rec.test_case_id].append(rec)
    out: dict[uuid.UUID, TestRecord] = {}
    for tc_id, recs in per_case.items():
        out[tc_id] = pick_latest(recs, (current_versions or {}).get(tc_id)) or recs[0]
    return out


def test_case_status(rec: TestRecord | None, test_case_version_no: int, suspect: bool = False) -> str:
    """The verification status of one test case on one ``verifies`` link, from the result that counts (``rec``, see
    :func:`latest_results`): ``failed`` (failed or blocked) > ``retest`` (the result is for an older version of the
    test case, or the link is suspect) > ``not_run`` (no result, or a result that says neither passed nor failed) >
    ``passed``. The one rule behind the verification status of an item and of the function-orientation views."""
    if rec is None:
        return "not_run"
    if rec.result in ("failed", "blocked"):
        return "failed"
    if rec.test_case_version_no < test_case_version_no or suspect:
        return "retest"
    return "passed" if rec.result == "passed" else "not_run"


def verification_status(db: Session, project: Project, targets: list[Item], variant: str | None = None
                        ) -> dict[uuid.UUID, dict[str, Any]]:
    types = _verification_link_types(project)
    status: dict[uuid.UUID, dict[str, Any]] = {t.id: {"status": "none", "tests": []} for t in targets}
    if not targets or not types:
        return status
    rows = db.execute(
        select(Link, Item).join(Item, Item.id == Link.source_id)
        .where(Link.target_id.in_(status.keys()), Link.type_key.in_(types), Link.deleted_at.is_(None),
               Item.deleted_at.is_(None))
    ).all()
    tc_ids = list({tc.id for _, tc in rows})
    latest = latest_results(db, project, tc_ids, variant, {tc.id: tc.version_no for _, tc in rows})
    for link, tc in rows:
        rec = latest.get(tc.id)
        st = test_case_status(rec, tc.version_no, link.suspect)
        status[link.target_id]["tests"].append({
            "key": tc.key, "title": tc.title, "status": st, "suspect": link.suspect,
            "result": rec.result if rec else None,
            "executed_at": rec.executed_at.isoformat() if rec and rec.executed_at else None,
            "tested_version": f"{rec.test_case_revision}" if rec else None,
        })
    order = ["failed", "retest", "not_run", "passed"]
    for entry in status.values():
        tests = entry["tests"]
        if tests:
            entry["status"] = next(s for s in order if any(t["status"] == s for t in tests))
    return status


def coverage(db: Session, project: Project, type_key: str, variant: str | None = None) -> dict[str, Any]:
    """Coverage of one item type: refinement, allocation and verification per item."""
    reqs = db.execute(
        select(Item).where(Item.project_id == project.id, Item.type_key == type_key, Item.deleted_at.is_(None))
        .order_by(Item.seq)
    ).scalars().all()
    ids = [r.id for r in reqs]
    counts: dict[uuid.UUID, dict[str, int]] = {i: defaultdict(int) for i in ids}
    suspects: dict[uuid.UUID, int] = defaultdict(int)
    if ids:
        for link in db.execute(
            select(Link).join(Item, Item.id == Link.source_id)
            .where(Link.target_id.in_(ids), Link.deleted_at.is_(None), Item.deleted_at.is_(None))
        ).scalars():
            counts[link.target_id][link.type_key] += 1
            if link.suspect:
                suspects[link.target_id] += 1
    ver = verification_status(db, project, list(reqs), variant)
    sem = project.model.semantics
    rows = []
    for r in reqs:
        s = state_def(project, r)
        rows.append({
            "id": str(r.id), "key": r.key, "title": r.title, "state": r.state,
            "state_label": s.label if s else None, "version": r.version_label,
            "refined_by": counts[r.id].get(sem.derives_link, 0),
            "satisfied_by": counts[r.id].get(sem.satisfies_link, 0),
            "verified_by": counts[r.id].get(sem.verifies_link, 0),
            "suspect_links": suspects.get(r.id, 0),
            "verification": ver[r.id]["status"],
        })
    total = len(rows) or 1
    return {
        "type": type_key,
        "total": len(rows),
        "allocated_pct": round(100 * sum(1 for r in rows if r["satisfied_by"]) / total),
        "refined_pct": round(100 * sum(1 for r in rows if r["refined_by"]) / total),
        "verified_pct": round(100 * sum(1 for r in rows if r["verification"] == "passed") / total),
        "with_tests_pct": round(100 * sum(1 for r in rows if r["verified_by"]) / total),
        "rows": rows,
    }


def maturity(db: Session, project: Project, element_type: str | None = None,
             variant: str | None = None) -> list[dict[str, Any]]:
    """Maturity per element: specified / realised / verified / validated.

    * specified — requirements are allocated to the element and all of them are released
    * realised  — the element itself is released
    * verified  — every allocated requirement (and the element itself, if tested) passed verification
    * validated — every stakeholder requirement upstream of the allocated requirements passed
    """
    sem = project.model.semantics
    types = [element_type] if element_type else sem.element_types
    elements = db.execute(
        select(Item).where(Item.project_id == project.id, Item.type_key.in_(types), Item.deleted_at.is_(None))
        .order_by(Item.seq)
    ).scalars().all()
    out = []
    for el in elements:
        reqs = db.execute(
            select(Item).join(Link, Link.target_id == Item.id)
            .where(Link.source_id == el.id, Link.type_key == sem.satisfies_link, Link.deleted_at.is_(None),
                   Item.deleted_at.is_(None))
        ).scalars().all()
        released = [r for r in reqs if (s := state_def(project, r)) and s.released]
        specified = "done" if reqs and len(released) == len(reqs) else ("partial" if reqs else "none")
        el_state = state_def(project, el)
        realised = "done" if el_state and el_state.released else (
            "partial" if el_state and el_state.category == "review" else "none")
        ver = verification_status(db, project, [*reqs, el], variant)
        req_status = [ver[r.id]["status"] for r in reqs]
        if ver[el.id]["status"] != "none":
            req_status.append(ver[el.id]["status"])
        verified = ("done" if req_status and all(s == "passed" for s in req_status)
                    else "partial" if any(s == "passed" for s in req_status) else "none")
        upstream = _upstream_stakeholder(db, project, [r.id for r in reqs])
        up_status = verification_status(db, project, upstream, variant)
        vals = [v["status"] for v in up_status.values()]
        validated = ("done" if vals and all(s == "passed" for s in vals)
                     else "partial" if any(s == "passed" for s in vals) else "none")
        out.append({"id": str(el.id), "key": el.key, "title": el.title, "level": el.fields.get("level"),
                    "state": el.state, "version": el.version_label, "requirements": len(reqs),
                    "specified": specified, "realised": realised, "verified": verified, "validated": validated})
    return out


def _upstream_stakeholder(db: Session, project: Project, req_ids: list[uuid.UUID]) -> list[Item]:
    sem = project.model.semantics
    stakeholder_types = [t for t in sem.stakeholder_types if project.model.item_type(t)]
    if not req_ids or not stakeholder_types:
        return []
    seen = set(req_ids)
    frontier = list(req_ids)
    found: dict[uuid.UUID, Item] = {}
    while frontier:
        rows = db.execute(
            select(Item).join(Link, Link.target_id == Item.id)
            .where(Link.source_id.in_(frontier), Link.type_key == sem.derives_link, Link.deleted_at.is_(None),
                   Item.deleted_at.is_(None))
        ).scalars().all()
        frontier = []
        for it in rows:
            if it.id in seen:
                continue
            seen.add(it.id)
            frontier.append(it.id)
            if it.type_key in stakeholder_types:
                found[it.id] = it
    return list(found.values())
