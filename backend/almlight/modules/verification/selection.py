"""Selection: how test cases get into a test run.

One resolver turns a *source* — keys, a document (live, or frozen on a baseline) or a query — into an ordered list of
candidates; a dry run only reports them, ``apply`` writes the records in one transaction. Provenance (``source``,
``source_item_id``, ``baseline_id``) and the pin live on each record, so one run can mix sources and nothing about the
selection is hidden outside the records (ADR-0037).

Everything is read through the project: keys, documents, baselines and queries cannot reach another project.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from almlight.core.errors import CONFLICT_MESSAGE, Conflict, NotFound, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.baselines import service as baselines_svc
from almlight.modules.baselines.models import Baseline, BaselineItem
from almlight.modules.identity.models import User
from almlight.modules.io import document_snapshot
from almlight.modules.items import query as item_query
from almlight.modules.items import service as items_svc
from almlight.modules.items.lifecycle import ensure_editable
from almlight.modules.items.models import Item
from almlight.modules.projects.access import SYSTEM_READER
from almlight.modules.projects.models import Project
from almlight.modules.verification import service
from almlight.modules.verification.models import TestRecord
from almlight.modules.verification.schemas import SelectionIn

MAX_RECORDS = 5000  # test cases in one run
MAX_QUERY = 5000  # candidates of one query
STATUSES = ("new", "already_in_run", "pinned_existing", "version_conflict", "obsolete_skipped", "unreleased_skipped",
            "deleted_skipped", "not_a_test_case")


@dataclass
class Candidate:
    item: Item
    version_no: int
    revision: str
    iteration: int
    position: int | None = None
    state: str | None = None
    status: str = "new"
    record_version_no: int | None = None  # version the run's existing record executes (version_conflict)
    record: TestRecord | None = None      # the run's existing record of this case, if any

    @property
    def version_label(self) -> str:
        return f"{self.revision}.{self.iteration}"


@dataclass
class Resolved:
    source: str                      # keys | document | query
    record_source: str               # manual | document | baseline | query — what the new records carry
    document: Item | None = None
    baseline: Baseline | None = None
    pinned: bool = False
    truncated: bool = False
    candidates: list[Candidate] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in STATUSES}
        for c in self.candidates:
            out[c.status] += 1
        return out


@dataclass
class ApplyResult:
    resolved: Resolved
    added: int


def _is_structure_root(project: Project, item: Item) -> bool:
    return any(lt.structural and ("*" in lt.sources or item.type_key in lt.sources) for lt in project.model.link_types)


def _state_def(project: Project, type_key: str, state: str | None):
    wf = project.model.workflow_for(type_key)
    return wf.state(state) if wf and state else None


def _variant_key(db: Session, project: Project, run: Item | None, src: SelectionIn) -> str | None:
    """The variant whose applicability filters a document selection: the explicit one, else the run's own (if it
    names a variant of this project)."""
    if not src.apply_variant:
        return None
    if src.variant:
        if not service._is_variant(db, project, src.variant.upper()):
            raise NotFound(f"Variant '{src.variant}' not found in project {project.key}")
        return src.variant.upper()
    own = str(run.fields.get("variant") or "").upper() if run is not None else ""
    return own if own and service._is_variant(db, project, own) else None


def _from_keys(db: Session, project: Project, src: SelectionIn) -> Resolved:
    """Test cases by key or by item id (the id is the identity; a key only names an item of this project). A case named
    twice — by key and by id — is one candidate."""
    sem = project.model.semantics
    tokens = list(dict.fromkeys(k.strip() for k in src.keys if k.strip()))
    ids: list[uuid.UUID] = []
    names: list[str] = []
    for t in tokens:
        try:
            ids.append(uuid.UUID(t))
        except ValueError:
            names.append(t.upper())
    by_id: dict[uuid.UUID, Item] = {}
    by_key: dict[str, Item] = {}
    if tokens:
        stmt = select(Item).where(Item.project_id == project.id, Item.deleted_at.is_(None),
                                  or_(Item.key.in_(names), Item.id.in_(ids)))
        for i in db.execute(stmt).scalars():
            by_id[i.id] = i
            by_key[i.key] = i
    out = Resolved("keys", "manual", pinned=src.pin)
    seen: set[uuid.UUID] = set()
    for t in tokens:
        try:
            item = by_id.get(uuid.UUID(t))
        except ValueError:
            item = by_key.get(t.upper())
        if item is None:
            item = items_svc.get_item(db, project, t)  # 404 for an unknown or foreign key / id
        if item.id in seen:
            continue
        seen.add(item.id)
        if item.type_key not in sem.test_case_types:
            raise ValidationFailed(f"{item.key} is not a test case")
        out.candidates.append(Candidate(item, item.version_no, item.revision, item.iteration, None, item.state))
    return out


def _from_document(db: Session, project: Project, run: Item | None, src: SelectionIn) -> Resolved:
    sem = project.model.semantics
    if not src.document:
        raise ValidationFailed("A document selection needs the key of the document")
    doc = items_svc.get_item(db, project, src.document)
    if not _is_structure_root(project, doc):
        raise ValidationFailed(f"{doc.key} is not a document or structure root")
    baseline = baselines_svc.get_baseline(db, project, src.baseline) if src.baseline else None
    snap = document_snapshot.build_snapshot(db, project, doc, baseline_id=baseline.id if baseline else None,
                                            variant_key=_variant_key(db, project, run, src), numbering=False,
                                            viewer=SYSTEM_READER)  # only the keys of the test cases are read
    order: list[Any] = []
    seen: set[Any] = set()
    for n in snap.walk():  # depth first = document order; an item reused twice appears once, at its first place
        if n.type_key in sem.test_case_types and n.item_id not in seen:
            seen.add(n.item_id)
            order.append(n.item_id)
    out = Resolved("document", "baseline" if baseline else "document", doc, baseline,
                   pinned=bool(baseline) or src.pin)
    if not order:
        return out
    items = {i.id: i for i in db.execute(select(Item).where(Item.id.in_(order), Item.project_id == project.id)
                                         ).scalars()}
    entries = {bi.item_id: bi for bi in db.execute(select(BaselineItem).where(
        BaselineItem.baseline_id == baseline.id, BaselineItem.item_id.in_(order))).scalars()} if baseline else {}
    start = db.execute(select(func.max(TestRecord.position)).where(TestRecord.run_id == run.id)).scalar() \
        if run is not None else None
    n = start or 0  # positions count the items kept only: a gap would tell how many were dropped, and where
    for iid in order:
        item = items.get(iid)
        if item is None:
            continue
        if baseline:
            bi = entries.get(iid)
            if bi is None:
                continue
            n += 1
            out.candidates.append(Candidate(item, bi.version_no, bi.revision, bi.iteration, n, bi.state))
        else:
            n += 1
            out.candidates.append(Candidate(item, item.version_no, item.revision, item.iteration, n, item.state))
    return out


def _from_query(db: Session, project: Project, user: User | None, src: SelectionIn) -> Resolved:
    sem = project.model.semantics
    spec = src.query
    if spec is None:
        raise ValidationFailed("A query selection needs a query")
    text, conditions = spec.q or None, item_query.parse_conditions(spec.cond)
    if spec.ql:
        more_text, more = item_query.parse_query(project, spec.ql)
        text = " ".join(x for x in (text, more_text) if x) or None
        conditions += more
    types = [t for t in spec.type if t in sem.test_case_types] if spec.type else list(sem.test_case_types)
    out = Resolved("query", "query", pinned=src.pin)
    if not types:
        return out
    items, total = items_svc.query_items(db, project, items_svc.ItemQuery(
        q=text, types=types, states=spec.state or None, conditions=conditions or None, sort="key", limit=MAX_QUERY,
        user_id=user.id if user else None), max_limit=MAX_QUERY)
    out.truncated = total > len(items)
    out.candidates = [Candidate(i, i.version_no, i.revision, i.iteration, None, i.state) for i in items]
    return out


def _existing_records(db: Session, run: Item) -> dict[Any, TestRecord]:
    return {r.test_case_id: r for r in db.execute(select(TestRecord).where(TestRecord.run_id == run.id)).scalars()}


def resolve(db: Session, project: Project, run: Item | None, src: SelectionIn, user: User | None = None) -> Resolved:
    """Pure read: the candidates of a selection and what applying them would do (``run`` None = no run yet)."""
    if src.source == "keys":
        res = _from_keys(db, project, src)
    elif src.source == "document":
        res = _from_document(db, project, run, src)
    else:
        res = _from_query(db, project, user, src)
    if src.include is not None:  # the ticked subset of an earlier preview
        wanted = {k.strip().upper() for k in src.include}  # item keys or item ids (§19.1)
        res.candidates = [c for c in res.candidates if c.item.key in wanted or str(c.item.id).upper() in wanted]
    existing = _existing_records(db, run) if run is not None else {}
    frozen_source = res.baseline is not None
    for c in res.candidates:
        sd = _state_def(project, c.item.type_key, c.state)
        rec = existing.get(c.item.id)
        if c.item.deleted_at is not None:
            c.status = "deleted_skipped"
        elif c.item.type_key not in project.model.semantics.test_case_types:
            c.status = "not_a_test_case"
        elif res.source != "keys" and not src.include_obsolete and sd is not None and sd.category == "obsolete":
            c.status = "obsolete_skipped"
        elif res.source != "keys" and src.only_released and not frozen_source and not (sd and sd.released):
            c.status = "unreleased_skipped"
        elif rec is not None:
            c.record = rec
            fixed = service.is_fixed(rec)
            c.record_version_no = rec.test_case_version_no if fixed else None
            if not fixed and res.pinned:
                c.status = "pinned_existing"  # it follows the head: freeze it on the version of this selection
            else:
                c.status = "version_conflict" if fixed and rec.test_case_version_no != c.version_no \
                    else "already_in_run"
    return res


def apply(db: Session, project: Project, actor: User, run: Item, src: SelectionIn) -> ApplyResult:
    """Add the selection's new test cases to the run: all of them or none. A completed or aborted run is refused
    (423); a case already in the run is skipped, and one in the run on another fixed version is reported and left
    alone."""
    items_svc.lock_item(db, run)  # concurrent changes of one run run one after the other: lock, then check its state
    ensure_editable(project, run)
    res = resolve(db, project, run, src, actor)
    new = [c for c in res.candidates if c.status == "new"]
    if new:
        have = db.execute(select(func.count()).select_from(TestRecord).where(TestRecord.run_id == run.id)).scalar_one()
        if have + len(new) > MAX_RECORDS:
            raise ValidationFailed(f"A test run can hold at most {MAX_RECORDS} test cases")
    pinned = res.pinned or src.pin
    pins = [c for c in res.candidates if c.status == "pinned_existing" and c.record is not None]
    for c in pins:  # a record that only follows the head takes the version (and the baseline) of this selection
        rec = c.record
        rec.test_case_version_no, rec.test_case_revision, rec.pinned = c.version_no, c.revision, True
        if res.baseline is not None:
            rec.source, rec.baseline_id = "baseline", res.baseline.id
            rec.source_item_id = res.document.id if res.document else rec.source_item_id
    try:
        with db.begin_nested():
            for c in new:
                db.add(service.new_record(
                    run, c.item, version_no=c.version_no, revision=c.revision, source=res.record_source,
                    source_item_id=res.document.id if res.document else None,
                    baseline_id=res.baseline.id if res.baseline else None, pinned=pinned, position=c.position))
            db.flush()
    except IntegrityError:  # the same case was added concurrently
        raise Conflict(CONFLICT_MESSAGE) from None
    if new:
        counts = res.counts
        audit.record(
            db, actor=actor, action="testrun.cases_added", entity_type="item", entity_id=run.id, project_id=project.id,
            summary=f"Added {len(new)} test case(s) to {run.key}",
            details={"source": res.record_source, "document": res.document.key if res.document else None,
                     "baseline": {"id": str(res.baseline.id), "name": res.baseline.name} if res.baseline else None,
                     "pinned": pinned, "added": [c.item.key for c in new][:200],
                     "skipped": {k: v for k, v in counts.items() if k not in ("new", "pinned_existing") and v}},
            related_ids=[run.id, *[c.item.id for c in new][:200]])
    if pins:
        audit.record(
            db, actor=actor, action="testrun.cases_pinned", entity_type="item", entity_id=run.id, project_id=project.id,
            summary=f"Pinned {len(pins)} test case(s) in {run.key}",
            details={"baseline": {"id": str(res.baseline.id), "name": res.baseline.name} if res.baseline else None,
                     "pinned": [c.item.key for c in pins][:200]},
            related_ids=[run.id, *[c.item.id for c in pins][:200]])
    return ApplyResult(res, len(new))


def to_json(res: Resolved, *, dry_run: bool, added: int = 0) -> dict[str, Any]:
    """The ``/selection`` response (without ``records``)."""
    b = res.baseline
    return {
        "dry_run": dry_run, "source": res.source, "record_source": res.record_source,
        "document": {"key": res.document.key, "title": res.document.title} if res.document else None,
        "baseline": {"id": str(b.id), "name": b.name, "created_at": b.created_at.isoformat(),
                     "revision_rule": b.revision_rule} if b else None,
        "pinned": res.pinned, "counts": res.counts, "added": added, "truncated": res.truncated,
        "candidates": [{
            "key": c.item.key, "title": c.item.title, "type": c.item.type_key, "state": c.state,
            "version": c.version_label, "version_no": c.version_no, "current_version": c.item.version_label,
            "current_version_no": c.item.version_no, "position": c.position, "status": c.status,
            "record_version_no": c.record_version_no,
        } for c in res.candidates],
    }
