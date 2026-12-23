"""Selection: how test cases get into a test run.

One resolver turns a *source* — keys, a document (live, or frozen on a baseline), a query, or earlier runs — into an
ordered list of candidates; a dry run only reports them, ``apply`` writes the records in one transaction. Provenance
(``source``, ``source_item_id``, ``baseline_id``) and the pin live on each record, so one run can mix sources and
nothing about the selection is hidden outside the records (ADR-0037).

Everything is read through the project: keys, documents, baselines and queries cannot reach another project.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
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
from almlight.modules.links.models import Link
from almlight.modules.planning import tree as plan_tree
from almlight.modules.projects.access import SYSTEM_READER
from almlight.modules.projects.models import Project
from almlight.modules.verification import service
from almlight.modules.verification.models import TestRecord
from almlight.modules.verification.schemas import RunSourceIn, SelectionIn

MAX_RECORDS = 5000  # test cases in one run
MAX_QUERY = 5000  # candidates of one query (and of one selection from earlier runs)
MAX_SOURCE_RUNS = 100  # earlier runs one selection reads when it takes them from a release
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
    source_item_id: uuid.UUID | None = None  # provenance of this one record, where it differs from the source's
    origin: dict[str, Any] | None = None  # source "run": which result of which earlier run put the case here

    @property
    def version_label(self) -> str:
        return f"{self.revision}.{self.iteration}"


@dataclass
class Resolved:
    source: str                      # keys | document | query | run
    record_source: str               # manual | document | baseline | query | run — what the new records carry
    document: Item | None = None
    baseline: Baseline | None = None
    pinned: bool = False
    truncated: bool = False
    from_runs: list[Item] = field(default_factory=list)  # source "run": the runs the cases were taken from
    from_release: Item | None = None                    # source "run" by release: that release
    run_filter: dict[str, Any] | None = None            # source "run": what was asked (for the audit entry)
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


def _cached(cache: dict[Any, Resolved] | None, key: tuple[Any, ...], build: Any) -> Resolved:
    """``build()`` once per ``key`` for the length of ``cache`` (one multi-run assignment) — the expensive part of a
    source (a document snapshot, a scan of earlier runs, a query) is the same for every target run. Every caller gets
    its own candidates: classifying them for one run must not touch the next run's."""
    if cache is None:
        res: Resolved = build()
        return res
    if key not in cache:
        cache[key] = build()
    hit = cache[key]
    return replace(hit, candidates=[replace(c) for c in hit.candidates])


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


def _from_document(db: Session, project: Project, run: Item | None, src: SelectionIn,
                   cache: dict[Any, Resolved] | None = None) -> Resolved:
    sem = project.model.semantics
    if not src.document:
        raise ValidationFailed("A document selection needs the key of the document")
    doc = items_svc.get_item(db, project, src.document)
    if not _is_structure_root(project, doc):
        raise ValidationFailed(f"{doc.key} is not a document or structure root")
    baseline = baselines_svc.get_baseline(db, project, src.baseline) if src.baseline else None
    variant = _variant_key(db, project, run, src)
    start = db.execute(select(func.max(TestRecord.position)).where(TestRecord.run_id == run.id)).scalar() \
        if run is not None else None

    def build() -> Resolved:
        snap = document_snapshot.build_snapshot(db, project, doc, baseline_id=baseline.id if baseline else None,
                                                variant_key=variant, numbering=False,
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

    return _cached(cache, ("document", doc.id, baseline.id if baseline else None, variant, start, src.pin), build)


def _from_query(db: Session, project: Project, user: User | None, src: SelectionIn,
                cache: dict[Any, Resolved] | None = None) -> Resolved:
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

    def build() -> Resolved:
        out = Resolved("query", "query", pinned=src.pin)
        if not types:
            return out
        items, total = items_svc.query_items(db, project, items_svc.ItemQuery(
            q=text, types=types, states=spec.state or None, conditions=conditions or None, sort="key",
            limit=MAX_QUERY, user_id=user.id if user else None), max_limit=MAX_QUERY)
        out.truncated = total > len(items)
        out.candidates = [Candidate(i, i.version_no, i.revision, i.iteration, None, i.state) for i in items]
        return out

    return _cached(cache, ("query", user.id if user else None, spec.model_dump_json(), src.pin), build)


def _check_run_source(src: SelectionIn) -> None:
    """The shape of a ``run`` selection — refused before anything is read."""
    if src.source != "run":
        if src.run is not None:  # the result filter must not be smuggled into another source
            raise ValidationFailed("A run selection is only for the source 'run'")
        return
    spec = src.run
    if spec is None:
        raise ValidationFailed("A run selection needs the earlier runs or a release to take the test cases from")
    has_runs = any(k.strip() for k in spec.runs)
    has_release = bool(spec.release and spec.release.strip())
    if has_runs == has_release:
        raise ValidationFailed("Name either the earlier runs or a release to take the test cases from — exactly one")


def _source_runs(db: Session, project: Project, run: Item | None, spec: RunSourceIn
                 ) -> tuple[list[Item], Item | None]:
    """The earlier runs of this project to read, and the release they were found through (if any)."""
    sem = project.model.semantics
    if any(k.strip() for k in spec.runs):
        found: dict[uuid.UUID, Item] = {}
        for key in dict.fromkeys(k.strip() for k in spec.runs if k.strip()):
            source = service.require_run(db, project, key)  # 404: unknown, another project's, or not a run
            if run is not None and source.id == run.id:
                raise ValidationFailed("A run cannot be selected from itself")
            found[source.id] = source
        return list(found.values()), None
    release = items_svc.get_item(db, project, str(spec.release).strip())  # 404 for another project's release
    if not sem.release_type or release.type_key != sem.release_type:
        raise ValidationFailed(f"{release.key} is not a release")
    if not sem.test_run_type or project.model.link_type(sem.planned_link) is None:
        return [], release
    scope = plan_tree.scope_ids(db, project, release.id, spec.subreleases)
    planned_here = select(Link.source_id).where(Link.type_key == sem.planned_link, Link.deleted_at.is_(None),
                                                Link.target_id.in_(scope))
    stmt = select(Item).where(Item.project_id == project.id, Item.type_key == sem.test_run_type,
                              Item.deleted_at.is_(None), Item.id.in_(planned_here))
    if run is not None:
        stmt = stmt.where(Item.id != run.id)  # the run being filled is never its own source
    runs = list(db.execute(stmt.order_by(Item.seq).limit(MAX_SOURCE_RUNS + 1)).scalars().all())
    if len(runs) > MAX_SOURCE_RUNS:  # the release holds more runs than one selection reads
        raise ValidationFailed(f"A run selection reads at most {MAX_SOURCE_RUNS} test runs")
    return runs, release


def _read_deciding(db: Session, project: Project, source_ids: list[uuid.UUID], wanted: frozenset[str]
                   ) -> tuple[list[tuple[Item, Any]], bool]:
    """The cases of the source runs that pass the result filter, with the record that decides each, in item order, and
    whether the list was cut at ``MAX_QUERY``.

    The deciding record is the one rule of ADR-0037 — :func:`service.pick_latest` and :func:`service.test_case_status`,
    the same calls as the roll-up of a plan — read against the case's *current* version: the newest executed record on
    it, else the newest executed one (which reads as "retest"); a case with no executed record is decided by a not-run
    one. ``wanted`` names raw results (none = every case); a case whose status is "not run" (a skipped result included,
    as in every other view) also answers to ``not_run``. Narrow columns only: step results and comments of the earlier
    runs are never read."""
    rows = db.execute(
        select(TestRecord.id, TestRecord.run_id, TestRecord.test_case_id, TestRecord.result, TestRecord.executed_at,
               TestRecord.test_case_version_no)
        .where(TestRecord.run_id.in_(source_ids))
        .order_by(TestRecord.executed_at.desc().nulls_last(), TestRecord.created_at.desc(), TestRecord.id)).all()
    executed: dict[uuid.UUID, list[Any]] = {}  # newest first
    idle: dict[uuid.UUID, Any] = {}            # the newest not-run record of a case
    for rec in rows:
        if rec.result == "not_run":
            idle.setdefault(rec.test_case_id, rec)
        else:
            executed.setdefault(rec.test_case_id, []).append(rec)
    case_ids = list({*executed, *idle})
    heads: dict[uuid.UUID, tuple[int, int]] = {}  # case id -> (version_no, seq): this project's cases only
    for i in range(0, len(case_ids), 5000):
        heads.update({cid: (v, seq) for cid, v, seq in db.execute(
            select(Item.id, Item.version_no, Item.seq).where(Item.id.in_(case_ids[i:i + 5000]),
                                                             Item.project_id == project.id)).all()})
    kept: list[tuple[int, uuid.UUID, Any]] = []
    for cid, (version_no, seq) in heads.items():
        rec = service.pick_latest(executed.get(cid, ()), version_no) or idle[cid]  # type: ignore[arg-type]
        status = service.test_case_status(rec, version_no)  # type: ignore[arg-type]
        if wanted and rec.result not in wanted and not (status == "not_run" and "not_run" in wanted):
            continue
        kept.append((seq, cid, rec))
    kept.sort(key=lambda k: k[0])
    truncated = len(kept) > MAX_QUERY
    kept = kept[:MAX_QUERY]
    by_id: dict[uuid.UUID, Item] = {}
    for i in range(0, len(kept), 1000):
        by_id.update({it.id: it for it in db.execute(
            select(Item).where(Item.id.in_([cid for _, cid, _ in kept[i:i + 1000]]))).scalars()})
    return [(by_id[cid], rec) for _, cid, rec in kept], truncated


def _from_runs(db: Session, project: Project, run: Item | None, src: SelectionIn,
               cache: dict[Any, Resolved] | None = None) -> Resolved:
    """The test cases of earlier runs, each judged by its result within those runs (:func:`_read_deciding`). A case
    is kept when that result is in ``results`` (no ``results`` = every case). It enters the run at its *current*
    version, unpinned unless ``pin``: the earlier record's version and pin are deliberately not inherited, a regression
    run tests the head. Provenance per record: the run that holds the deciding record. Like the ``query`` source it is
    cut at ``MAX_QUERY`` cases (``truncated``)."""
    spec = src.run
    if spec is None:  # _check_run_source has refused this before
        raise ValidationFailed("A run selection needs the earlier runs or a release to take the test cases from")
    sources, release = _source_runs(db, project, run, spec)
    wanted = frozenset(spec.results)

    def build() -> Resolved:
        out = Resolved("run", "run", pinned=src.pin, from_runs=sources, from_release=release,
                       run_filter={"results": list(dict.fromkeys(spec.results)), "subreleases": spec.subreleases})
        if not sources:
            return out
        by_run = {r.id: r for r in sources}
        found, out.truncated = _read_deciding(db, project, list(by_run), wanted)
        for item, rec in found:
            out.candidates.append(Candidate(
                item, item.version_no, item.revision, item.iteration, None, item.state, source_item_id=rec.run_id,
                origin={"run": by_run[rec.run_id].key, "result": rec.result, "version_no": rec.test_case_version_no,
                        "executed_at": rec.executed_at.isoformat() if rec.executed_at else None}))
        return out

    return _cached(cache, ("run", tuple(sorted(r.id for r in sources)), wanted, release and release.id,
                           spec.subreleases, src.pin), build)


def _existing_records(db: Session, run: Item) -> dict[Any, TestRecord]:
    return {r.test_case_id: r for r in db.execute(select(TestRecord).where(TestRecord.run_id == run.id)).scalars()}


def resolve(db: Session, project: Project, run: Item | None, src: SelectionIn, user: User | None = None, *,
            cache: dict[Any, Resolved] | None = None) -> Resolved:
    """Pure read: the candidates of a selection and what applying them would do (``run`` None = no run yet).
    ``cache`` (a dict the caller keeps) lets several runs share the expensive part of the source."""
    _check_run_source(src)
    if src.source == "keys":
        res = _from_keys(db, project, src)
    elif src.source == "document":
        res = _from_document(db, project, run, src, cache)
    elif src.source == "run":
        res = _from_runs(db, project, run, src, cache)
    else:
        res = _from_query(db, project, user, src, cache)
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


def ensure_capacity(db: Session, run: Item | None, new: int) -> None:
    """A run holds at most ``MAX_RECORDS`` test cases: refuse an addition that would exceed it (422). ``run`` None: a
    run that does not exist yet."""
    if new:
        have = 0 if run is None else db.execute(
            select(func.count()).select_from(TestRecord).where(TestRecord.run_id == run.id)).scalar_one()
        if have + new > MAX_RECORDS:
            raise ValidationFailed(f"A test run can hold at most {MAX_RECORDS} test cases")


def apply(db: Session, project: Project, actor: User, run: Item, src: SelectionIn, *,
          cache: dict[Any, Resolved] | None = None) -> ApplyResult:
    """Add the selection's new test cases to the run: all of them or none. A completed or aborted run is refused
    (423); a case already in the run is skipped, and one in the run on another fixed version is reported and left
    alone."""
    items_svc.lock_item(db, run)  # concurrent changes of one run run one after the other: lock, then check its state
    ensure_editable(project, run)
    res = resolve(db, project, run, src, actor, cache=cache)
    new = [c for c in res.candidates if c.status == "new"]
    ensure_capacity(db, run, len(new))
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
                    source_item_id=c.source_item_id or (res.document.id if res.document else None),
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
                     **({"runs": [r.key for r in res.from_runs][:50], "release": res.from_release.key
                         if res.from_release else None, **(res.run_filter or {})} if res.source == "run" else {}),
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
        **({"from_runs": [{"key": r.key, "title": r.title} for r in res.from_runs],
            "release": {"key": res.from_release.key, "title": res.from_release.title} if res.from_release else None,
            **(res.run_filter or {})} if res.source == "run" else {}),
        "baseline": {"id": str(b.id), "name": b.name, "created_at": b.created_at.isoformat(),
                     "revision_rule": b.revision_rule} if b else None,
        "pinned": res.pinned, "counts": res.counts, "added": added, "truncated": res.truncated,
        "candidates": [{
            "key": c.item.key, "title": c.item.title, "type": c.item.type_key, "state": c.state,
            "version": c.version_label, "version_no": c.version_no, "current_version": c.item.version_label,
            "current_version_no": c.item.version_no, "position": c.position, "status": c.status,
            "record_version_no": c.record_version_no, **({"origin": c.origin} if c.origin else {}),
        } for c in res.candidates],
    }
