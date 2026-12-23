"""ERP handover: released part masters, a bill of materials and the routing as files for any ERP, with a configurable
column mapping, and the ERP's material numbers back (docs/17, section "ERP handover").

The export reads the structure the way the BOM does (``bom_rows`` of one structure view, ADR-0046), builds a
:class:`Snapshot` (parts, lines, operations) and renders three tables from it: ``materials``, ``bom`` and - where the
model binds operations (``semantics.operation_type`` / ``operation_link``) - ``routing``. A baseline of the same
structure gives a second snapshot; the delta of the two (added, changed, removed) selects the rows.

The column layout is data: a preset (``generic`` or ``sap_like``) plus per-column overrides, every column naming its
source (``item.key``, ``field.<key>``, ``line.quantity``, ``const:<text>`` ...). The mapping is validated before
anything is read. Numbers come back as external references (system ``erp``, kind ``material``); nothing in this module
writes an item version.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from almlight import __version__
from almlight.core.errors import ValidationFailed
from almlight.modules.baselines import service as baselines
from almlight.modules.baselines.models import Baseline, BaselineLink
from almlight.modules.bom import rollup
from almlight.modules.bom.router import MAX_ROWS, bom_rows
from almlight.modules.identity.models import User
from almlight.modules.integrations.models import ExternalRef
from almlight.modules.io import xlsx_safe
from almlight.modules.items.models import Item, ItemVersion
from almlight.modules.links.models import Link
from almlight.modules.projects.marking import Stamp, stamp_workbook
from almlight.modules.projects.metamodel import BomViewDef
from almlight.modules.projects.models import Project

SYSTEM = "erp"
KIND = "material"
FILES = ("materials", "bom", "routing")
DEFAULT_UNIT = "pcs"
MAX_NUMBERS_ROWS = 20_000
MAX_OVERRIDES = 60
NUMBER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,39}")
COLUMN_ID_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
MAX_TARGET = 64
MAX_CONST = 200


def fmt(template: str, *parts: Any) -> str:
    """Fill the ``{}`` of a message template in order (the templates are what ``locales/de.json`` translates)."""
    pieces = template.split("{}")
    return "".join(p + (str(parts[i]) if i < len(parts) else "") for i, p in enumerate(pieces[:-1])) + pieces[-1]


def refuse(message: str, reason: str, problems: list[str] | None = None, **details: Any) -> ValidationFailed:
    """A 422 whose reasons are listed in ``blocked_by`` (translated by the error handler) and machine readable
    in ``details``."""
    return ValidationFailed(message, {"reason": reason, **({"blocked_by": problems[:50]} if problems else {}),
                                      **details})


# --- the snapshot: what the export is made of -----------------------------------------------------------------------


@dataclass
class Part:
    id: uuid.UUID
    key: str
    project: str
    type: str
    type_label: str
    title: str
    revision: str
    version: str
    version_id: uuid.UUID | None
    state: str
    state_key: str | None
    released: bool
    fields: dict[str, Any]
    erp_number: str | None = None

    @property
    def material_number(self) -> str:
        return self.erp_number or self.key


@dataclass
class Line:
    link_id: str
    parent: str
    component: str
    attrs: dict[str, Any]


@dataclass
class Op:
    link_id: str
    assembly: str
    part: Part


@dataclass
class Snapshot:
    root: str
    parts: dict[str, Part] = field(default_factory=dict)      # by item key; root first, then in structure order
    lines: list[Line] = field(default_factory=list)           # one per link, grouped by parent in structure order
    ops: list[Op] = field(default_factory=list)
    ops_known: bool = True       # False: the baseline holds no operations (a baseline of a structure), no routing delta

    def positions(self) -> dict[str, str]:
        """``line.position`` per link: the find number, else 10, 20, 30 ... in the order of the parent's lines."""
        out: dict[str, str] = {}
        counter: dict[str, int] = {}
        for ln in self.lines:
            counter[ln.parent] = counter.get(ln.parent, 0) + 1
            find = str(ln.attrs.get("find_number") or "").strip()
            out[ln.link_id] = find or str(counter[ln.parent] * 10)
        return out

    def units(self) -> dict[str, str]:
        """The unit a part is used with (first line that names one), the base unit of its material."""
        out: dict[str, str] = {}
        for ln in self.lines:
            unit = ln.attrs.get("unit")
            if unit and ln.component not in out:
                out[ln.component] = str(unit)
        return out


def _part_from_item(project: Project, item: Item) -> Part:
    model = project.model
    wf = model.workflow_for(item.type_key)
    st = wf.state(item.state) if wf else None
    t = model.item_type(item.type_key)
    return Part(id=item.id, key=item.key, project=project.key, type=item.type_key,
                type_label=t.label if t else item.type_key,
                title=item.title, revision=item.revision, version=item.version_label, version_id=item.head_version_id,
                state=st.label if st else (item.state or ""), state_key=item.state, released=bool(st and st.released),
                fields=dict(item.fields or {}))


def _part_from_version(project: Project, item: Item, v: ItemVersion, state_key: str | None) -> Part:
    model = project.model
    wf = model.workflow_for(item.type_key)
    st = wf.state(state_key) if wf else None
    t = model.item_type(item.type_key)
    return Part(id=item.id, key=item.key, project=project.key, type=item.type_key,
                type_label=t.label if t else item.type_key,
                title=v.title, revision=v.revision, version=v.version_label, version_id=v.id,
                state=st.label if st else (state_key or ""), state_key=state_key, released=bool(st and st.released),
                fields=dict(v.fields or {}))


def _effective(attrs: dict[str, Any], on: date | None) -> bool:
    if on is None:
        return True
    try:
        start, end = attrs.get("effective_from"), attrs.get("effective_to")
        if start and date.fromisoformat(str(start)[:10]) > on:
            return False
        if end and date.fromisoformat(str(end)[:10]) < on:
            return False
    except ValueError:
        return True
    return True


LINE_KEYS = ("quantity", "unit", "find_number", "effective_from", "effective_to")


def current_snapshot(db: Session, project: Project, root: Item, view: BomViewDef, effective: date | None,
                     viewer: User) -> Snapshot:
    rows = bom_rows(db, project, root, effective=effective, viewer=viewer, view=view, keep_items=True)
    if len(rows) >= MAX_ROWS:
        raise refuse("The structure is too large to hand over in one file", "structure_too_large")
    foreign = [r for r in rows if r.get("redacted") or r.get("project") != project.key]
    if foreign:
        raise refuse(fmt("The structure contains {} line(s) of other projects; only the structure of one project can "
                         "be handed over", len(foreign)), "foreign_lines")
    snap = Snapshot(root=root.key)
    snap.parts[root.key] = _part_from_item(project, root)
    by_parent: dict[str, list[Line]] = {}
    seen: set[str] = set()
    for r in rows:
        item: Item = r["_item"]
        snap.parts.setdefault(item.key, _part_from_item(project, item))
        if r["link_id"] in seen:
            continue
        seen.add(r["link_id"])
        parent = r["path"].split("/")[-2]
        by_parent.setdefault(parent, []).append(Line(r["link_id"], parent, item.key, {k: r.get(k) for k in LINE_KEYS}))
    for lines in by_parent.values():
        snap.lines.extend(lines)
    _attach_line_attributes(db, project, snap)
    _current_operations(db, project, snap)
    return snap


def _attach_line_attributes(db: Session, project: Project, snap: Snapshot) -> None:
    """The extra attributes of the link types of the view (``line.<key>`` sources)."""
    ids = [uuid.UUID(ln.link_id) for ln in snap.lines]
    if not ids:
        return
    links = {str(link.id): link for link in db.execute(select(Link).where(Link.id.in_(ids))).scalars()}
    for ln in snap.lines:
        link = links.get(ln.link_id)
        if link is not None:
            ln.attrs.update({k: v for k, v in (link.attributes or {}).items() if k not in ln.attrs})


def _finite(value: Any, fallback: float) -> float:
    """A number a sort or a comparison can use: ``fallback`` for anything that is no finite double (text, a boolean, an
    integer of hundreds of digits, inf, nan)."""
    number = rollup.number(value)
    return fallback if number is None else number


def _op_sequence(project: Project, part: Part) -> float:
    value = part.fields.get(project.model.semantics.operation_sequence_field)
    return _finite(value, float("inf"))


def routing_bound(project: Project) -> bool:
    sem = project.model.semantics
    return bool(sem.operation_type and sem.operation_link)


def _current_operations(db: Session, project: Project, snap: Snapshot) -> None:
    if not routing_bound(project):
        return
    sem = project.model.semantics
    index = {p.id: p.key for p in snap.parts.values()}
    rows = db.execute(
        select(Link, Item).join(Item, Item.id == Link.target_id)
        .where(Link.source_id.in_(list(index)), Link.type_key == sem.operation_link, Link.deleted_at.is_(None),
               Item.deleted_at.is_(None), Item.type_key == sem.operation_type, Item.project_id == project.id)
        .order_by(Link.position.nulls_last(), Item.key)).all()
    order = {key: n for n, key in enumerate(snap.parts)}
    ops = [Op(str(link.id), index[link.source_id], _part_from_item(project, item)) for link, item in rows]
    ops.sort(key=lambda o: (order[o.assembly], _op_sequence(project, o.part)))
    snap.ops = ops


def baseline_snapshot(db: Session, project: Project, baseline: Baseline, root: Item, view: BomViewDef,
                      effective: date | None) -> Snapshot:
    """The structure of ``root`` as the baseline froze it: items at their baselined versions, lines from the baselined
    links (quantities included), walked the same way ``bom_rows`` walks the live structure."""
    parts: dict[uuid.UUID, Part] = {}
    for bi, v, it in baselines.baseline_entries(db, baseline):
        parts[it.id] = _part_from_version(project, it, v, bi.state)
    if root.id not in parts:
        raise refuse(fmt("The baseline '{}' does not contain {}", baseline.name, root.key), "baseline_without_root")
    links = db.execute(select(BaselineLink).where(BaselineLink.baseline_id == baseline.id)).scalars().all()
    children: dict[uuid.UUID, list[BaselineLink]] = {}
    ops_by_source: dict[uuid.UUID, list[BaselineLink]] = {}
    sem = project.model.semantics
    for bl in links:
        if bl.type_key in view.links and bl.target_id in parts:
            children.setdefault(bl.source_id, []).append(bl)
        elif sem.operation_link and bl.type_key == sem.operation_link and bl.target_id in parts \
                and parts[bl.target_id].type == sem.operation_type:
            ops_by_source.setdefault(bl.source_id, []).append(bl)
    big = float("inf")
    for group in (*children.values(), *ops_by_source.values()):
        group.sort(key=lambda b: (b.position if b.position is not None else big, parts[b.target_id].key))

    snap = Snapshot(root=root.key, ops_known=baseline.scope_root_id is None)   # only a baseline of the whole project
    snap.parts[root.key] = parts[root.id]                                      # holds items that are not structure
    by_parent: dict[str, list[Line]] = {}
    seen_links: set[uuid.UUID] = set()
    # An iterative depth-first walk in the order the structure is listed. Every item is expanded once: a link is a
    # line once anyway (unique by its id), so a subassembly that is shared by many parents costs one visit, not one
    # per path (a lattice of shared subassemblies has exponentially many paths), and a deep chain cannot exhaust the
    # recursion limit. A link back to an item on the way down (a cycle) is left out, as it always was.
    expanded: set[uuid.UUID] = {root.id}
    on_way: set[uuid.UUID] = {root.id}
    stack: list[tuple[uuid.UUID, int]] = [(root.id, 0)]
    while stack:
        source, at = stack.pop()
        kids = children.get(source, [])
        descend: uuid.UUID | None = None
        while at < len(kids) and descend is None:
            bl = kids[at]
            at += 1
            if bl.target_id in on_way or not _effective(bl.attributes or {}, effective):
                continue
            child = parts[bl.target_id]
            snap.parts.setdefault(child.key, child)
            if bl.link_id not in seen_links:
                if len(seen_links) + 1 >= MAX_ROWS:
                    raise refuse("The structure is too large to hand over in one file", "structure_too_large")
                seen_links.add(bl.link_id)
                attrs = {k: (bl.attributes or {}).get(k) for k in LINE_KEYS}
                attrs.update({k: v for k, v in (bl.attributes or {}).items() if k not in attrs})
                by_parent.setdefault(parts[source].key, []).append(
                    Line(str(bl.link_id), parts[source].key, child.key, attrs))
            if bl.target_id not in expanded:
                expanded.add(bl.target_id)
                descend = bl.target_id
        if descend is not None:
            stack.append((source, at))
            stack.append((descend, 0))
            on_way.add(descend)
        else:
            on_way.discard(source)
    for lines in by_parent.values():
        snap.lines.extend(lines)
    in_structure = {p.id: p.key for p in snap.parts.values()}
    for source_id, group in ops_by_source.items():
        if source_id in in_structure:
            snap.ops.extend(Op(str(bl.link_id), in_structure[source_id], parts[bl.target_id]) for bl in group)
    order = {key: n for n, key in enumerate(snap.parts)}
    snap.ops.sort(key=lambda o: (order[o.assembly], _op_sequence(project, o.part)))
    return snap


def erp_numbers(db: Session, project: Project, item_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The ERP material number of each item that has one. An item with two different numbers is refused: the handover
    would have to guess."""
    if not item_ids:
        return {}
    found: dict[uuid.UUID, set[str]] = {}
    for item_id, number in db.execute(select(ExternalRef.item_id, ExternalRef.external_id).where(
            ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM, ExternalRef.kind == KIND,
            ExternalRef.item_id.in_(item_ids))).all():
        found.setdefault(item_id, set()).add(number)
    return {i: next(iter(n)) for i, n in found.items() if len(n) == 1}


def _check_unambiguous(db: Session, project: Project, item_ids: list[uuid.UUID]) -> None:
    if not item_ids:
        return
    counts: dict[uuid.UUID, int] = {}
    for (item_id,) in db.execute(select(ExternalRef.item_id).where(
            ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM, ExternalRef.kind == KIND,
            ExternalRef.item_id.in_(item_ids))).all():
        counts[item_id] = counts.get(item_id, 0) + 1
    many = [i for i, n in counts.items() if n > 1]
    if many:
        keys = sorted(k for (k,) in db.execute(select(Item.key).where(Item.id.in_(many))).all())
        raise refuse(fmt("{} item(s) have more than one ERP material number: {}", len(keys), ", ".join(keys[:10])),
                     "ambiguous_erp_numbers", keys[:20])


def _check_unique(db: Session, numbers: dict[uuid.UUID, str]) -> None:
    """A material number belongs to one item. The numbers import keeps it that way, but two imports at the same moment
    or a number written by other means could break it, and a handover with two materials under one number is wrong.
    Numbers are compared without regard to case: the ERP system does not tell ``A-1`` from ``a-1`` either."""
    owners: dict[str, list[uuid.UUID]] = {}
    for item_id, number in numbers.items():
        owners.setdefault(number.upper(), []).append(item_id)
    clash = {n: ids for n, ids in owners.items() if len(ids) > 1}
    if not clash:
        return
    key_of = dict(db.execute(select(Item.id, Item.key).where(
        Item.id.in_([i for ids in clash.values() for i in ids]))).all())
    texts = sorted(f"{n}: {', '.join(sorted(key_of.get(i, '?') for i in ids))}" for n, ids in clash.items())
    raise refuse(fmt("{} ERP material number(s) belong to more than one item: {}", len(texts), "; ".join(texts[:10])),
                 "duplicate_erp_numbers", texts[:20])


def lock_numbers(db: Session, project: Project) -> None:
    """Imports of ERP numbers into one project run one after the other: two simultaneous runs would each find a
    number free and give it to two items."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"erp-numbers:{project.id}"})


def apply_erp_numbers(db: Session, project: Project, snaps: list[Snapshot]) -> None:
    ids = list({p.id for s in snaps for p in s.parts.values()} | {o.part.id for s in snaps for o in s.ops})
    _check_unambiguous(db, project, ids)
    numbers = erp_numbers(db, project, ids)
    _check_unique(db, numbers)
    for s in snaps:
        for p in s.parts.values():
            p.erp_number = numbers.get(p.id)
        for o in s.ops:
            o.part.erp_number = numbers.get(o.part.id)


# --- the delta against a baseline ------------------------------------------------------------------------------------


@dataclass
class Delta:
    materials: dict[str, str] = field(default_factory=dict)         # item key -> added | changed | removed
    lines: dict[str, str] = field(default_factory=dict)             # link id -> added | changed | removed
    ops: dict[str, str] = field(default_factory=dict)               # link id -> added | changed | removed

    def counts(self) -> dict[str, dict[str, int]]:
        def tally(d: dict[str, str]) -> dict[str, int]:
            return {k: sum(1 for v in d.values() if v == k) for k in ("added", "changed", "removed")}
        return {"materials": tally(self.materials), "lines": tally(self.lines), "operations": tally(self.ops)}


def _line_signature(attrs: dict[str, Any]) -> tuple:
    q = _finite(attrs.get("quantity"), 1.0)
    return (q, str(attrs.get("unit") or DEFAULT_UNIT), str(attrs.get("find_number") or ""),
            str(attrs.get("effective_from") or ""), str(attrs.get("effective_to") or ""))


def compute_delta(cur: Snapshot, base: Snapshot) -> Delta:
    d = Delta()
    for key, part in cur.parts.items():
        old = base.parts.get(key)
        if old is None:
            d.materials[key] = "added"
        elif old.version_id != part.version_id:
            d.materials[key] = "changed"
    for key in base.parts:
        if key not in cur.parts:
            d.materials[key] = "removed"
    cur_lines = {ln.link_id: ln for ln in cur.lines}
    base_lines = {ln.link_id: ln for ln in base.lines}
    for lid, ln in cur_lines.items():
        old = base_lines.get(lid)
        if old is not None and _line_signature(old.attrs) != _line_signature(ln.attrs):
            d.lines[lid] = "changed"
    rest_cur = [ln for lid, ln in cur_lines.items() if lid not in base_lines]
    rest_base = [ln for lid, ln in base_lines.items() if lid not in cur_lines]
    pair = lambda ln: (ln.parent, ln.component)  # noqa: E731 - a line deleted and added again keeps its place
    by_pair_base: dict[tuple, list[Line]] = {}
    for ln in rest_base:
        by_pair_base.setdefault(pair(ln), []).append(ln)
    by_pair_cur: dict[tuple, list[Line]] = {}
    for ln in rest_cur:
        by_pair_cur.setdefault(pair(ln), []).append(ln)
    matched_base: set[str] = set()
    for p, group in by_pair_cur.items():
        olds = by_pair_base.get(p, [])
        if len(group) == 1 and len(olds) == 1:
            matched_base.add(olds[0].link_id)
            if _line_signature(olds[0].attrs) != _line_signature(group[0].attrs):
                d.lines[group[0].link_id] = "changed"
        else:
            for ln in group:
                d.lines[ln.link_id] = "added"
    for ln in rest_base:
        if ln.link_id not in matched_base:
            d.lines[ln.link_id] = "removed"
    cur_ops = {o.link_id: o for o in cur.ops}
    base_ops = {o.link_id: o for o in base.ops}
    for lid, o in cur_ops.items():
        old = base_ops.get(lid)
        if old is None:
            d.ops[lid] = "added"
        elif old.part.version_id != o.part.version_id or old.assembly != o.assembly:
            d.ops[lid] = "changed"
    for lid in base_ops:
        if lid not in cur_ops:
            d.ops[lid] = "removed"
    return d


def find_baseline(db: Session, project: Project, ref: str, root: Item) -> Baseline:
    """A baseline of this project by id or by name, taken of the same structure (the root or the whole project)."""
    ref = (ref or "").strip()
    found: Baseline | None = None
    try:
        candidate = db.get(Baseline, uuid.UUID(ref))
        found = candidate if candidate is not None and candidate.project_id == project.id else None
    except ValueError:
        named = db.execute(select(Baseline).where(Baseline.project_id == project.id,
                                                  Baseline.name == ref)).scalars().all()
        if len(named) > 1:
            raise refuse(fmt("{} baselines are named '{}': use the id", len(named), ref[:80]),
                         "ambiguous_baseline") from None
        found = named[0] if named else None
    if found is None:
        raise refuse("Baseline not found", "unknown_baseline")
    if found.scope_root_id not in (None, root.id):
        raise refuse(fmt("The baseline '{}' was taken of another structure than {}", found.name, root.key),
                     "baseline_other_root")
    return found


# --- mapping: presets, overrides, sources ---------------------------------------------------------------------------


@dataclass
class Column:
    id: str
    target: str
    source: str


def _c(id_: str, target: str, source: str, needs: str | None = None) -> dict[str, str | None]:
    return {"id": id_, "target": target, "source": source, "needs": needs}


# ``needs``: the column is left out where the model has no such item field ("field:<key>") or where no baseline is
# given ("delta"). Preset columns are a starting layout, not a certified interface of any ERP.
PRESETS: dict[str, dict[str, list[dict[str, str | None]]]] = {
    "generic": {
        "materials": [
            _c("material", "Material", "item.material_number"), _c("ariadne_key", "Ariadne key", "item.key"),
            _c("description", "Description", "item.title"), _c("type", "Type", "item.type_label"),
            _c("revision", "Revision", "item.revision"), _c("state", "State", "item.state"),
            _c("base_unit", "Base unit", "item.base_unit"),
            _c("part_number", "Part number", "field.part_number", "field:part_number"),
            _c("supplier", "Supplier", "field.supplier", "field:supplier"),
            _c("mass_g", "Mass [g]", "field.mass_g", "field:mass_g"),
            _c("change", "Change", "delta.change", "delta"),
        ],
        "bom": [
            _c("parent", "Parent", "parent.material_number"), _c("position", "Position", "line.position"),
            _c("component", "Component", "item.material_number"), _c("quantity", "Quantity", "line.quantity"),
            _c("unit", "Unit", "line.unit"), _c("valid_from", "Valid from", "line.effective_from"),
            _c("valid_to", "Valid to", "line.effective_to"), _c("parent_key", "Parent Ariadne key", "parent.key"),
            _c("component_key", "Component Ariadne key", "item.key"), _c("change", "Change", "delta.change", "delta"),
        ],
        "routing": [
            _c("assembly", "Assembly", "item.material_number"), _c("sequence", "Operation number", "op.sequence"),
            _c("operation", "Operation", "op.key"), _c("description", "Description", "op.title"),
            _c("work_center", "Work center", "op.work_center"), _c("setup_time", "Setup time [min]", "op.setup_time"),
            _c("run_time", "Run time per piece [min]", "op.run_time"),
            _c("assembly_key", "Assembly Ariadne key", "item.key"), _c("change", "Change", "delta.change", "delta"),
        ],
    },
    "sap_like": {
        "materials": [
            _c("material", "Material", "item.material_number"), _c("ariadne_key", "Ariadne Key", "item.key"),
            _c("material_type", "Material Type", "item.type_label"),
            _c("description", "Material Description", "item.title"),
            _c("base_unit", "Base Unit of Measure", "item.base_unit"),
            _c("old_number", "Old Material Number", "field.part_number", "field:part_number"),
            _c("gross_weight", "Gross Weight", "field.mass_g", "field:mass_g"),
            _c("weight_unit", "Weight Unit", "const:G", "field:mass_g"),
            _c("revision", "Revision Level", "item.revision"),
            _c("change", "Change Indicator", "delta.change", "delta"),
        ],
        "bom": [
            _c("header", "Header Material", "parent.material_number"),
            _c("item_number", "Item Number", "line.position"),
            _c("component", "Component", "item.material_number"),
            _c("quantity", "Component Quantity", "line.quantity"), _c("unit", "Component Unit", "line.unit"),
            _c("item_category", "Item Category", "const:L"), _c("valid_from", "Valid From", "line.effective_from"),
            _c("valid_to", "Valid To", "line.effective_to"), _c("header_key", "Ariadne Header Key", "parent.key"),
            _c("component_key", "Ariadne Component Key", "item.key"),
            _c("change", "Change Indicator", "delta.change", "delta"),
        ],
        "routing": [
            _c("material", "Material", "item.material_number"),
            _c("operation", "Operation/Activity Number", "op.sequence"),
            _c("work_center", "Work Center", "op.work_center"), _c("short_text", "Operation Short Text", "op.title"),
            _c("setup_time", "Setup Time", "op.setup_time"), _c("run_time", "Run Time", "op.run_time"),
            _c("time_unit", "Time Unit", "const:MIN"), _c("ariadne_key", "Ariadne Key", "item.key"),
            _c("change", "Change Indicator", "delta.change", "delta"),
        ],
    },
}
PRESET_NOTE = ("A preset is a starting layout with common column headings, not a certified interface of any ERP: "
               "check the headings against your ERP's import and override what differs.")
ITEM_ATTRS = ("key", "material_number", "erp_number", "title", "type", "type_label", "revision", "version", "state",
              "project", "base_unit")
PARENT_ATTRS = tuple(a for a in ITEM_ATTRS if a != "base_unit")
LINE_BUILTIN = ("position", "quantity", "unit", "find_number", "effective_from", "effective_to")
OP_ATTRS = ("key", "title", "revision", "state", "sequence", "work_center", "setup_time", "run_time")
SCOPES = {"materials": ("item", "field", "delta", "const"),
          "bom": ("item", "field", "parent", "line", "delta", "const"),
          "routing": ("item", "field", "op", "opfield", "delta", "const")}


def source_help(project: Project, view: BomViewDef) -> dict[str, list[str]]:
    """The valid sources of each file for this model and view (for the mapping editor and the error message)."""
    fields = sorted({f.key for t in project.model.item_types for f in t.fields})
    return {name: _sources_of(project, view, name, fields) for name in FILES}


def _line_attrs(project: Project, view: BomViewDef) -> list[str]:
    extra = {a.key for lt in project.model.link_types if lt.key in view.links for a in lt.attributes}
    return [*LINE_BUILTIN, *sorted(extra - set(LINE_BUILTIN))]


def _op_fields(project: Project) -> list[str]:
    op_type = project.model.semantics.operation_type
    t = project.model.item_type(op_type) if op_type else None
    return sorted(f.key for f in t.fields) if t else []


def _sources_of(project: Project, view: BomViewDef, file: str, fields: list[str]) -> list[str]:
    out: list[str] = []
    scopes = SCOPES[file]
    if "item" in scopes:
        out += [f"item.{a}" for a in ITEM_ATTRS]
    if "field" in scopes:
        out += [f"field.{k}" for k in fields]
    if "parent" in scopes:
        out += [f"parent.{a}" for a in PARENT_ATTRS]
    if "line" in scopes:
        out += [f"line.{a}" for a in _line_attrs(project, view)]
    if "op" in scopes:
        out += [f"op.{a}" for a in OP_ATTRS]
        out += [f"opfield.{k}" for k in _op_fields(project)]
    out += ["delta.change", "const:<text>"]
    return out


def check_source(project: Project, view: BomViewDef, file: str, source: str) -> tuple[str, tuple] | None:
    """``None`` when ``source`` is valid for the file, else why not as (message template, parts)."""
    if not isinstance(source, str) or not source.strip():
        return "the source is empty", ()
    if source.startswith("const:"):
        text = source[6:]
        if len(text) > MAX_CONST or re.search(r"[\x00-\x08\x0b-\x1f]", text):
            return "a constant is at most {} characters without control characters", (MAX_CONST,)
        return None
    shown = source[:60]
    scope, dot, name = source.partition(".")
    if not dot or scope not in SCOPES[file]:
        return "'{}' is not a source of the {} file", (shown, file)
    if scope == "item" and name not in ITEM_ATTRS:
        return "'{}' is not an attribute of an item", (shown,)
    if scope == "parent" and name not in PARENT_ATTRS:
        return "'{}' is not an attribute of the parent", (shown,)
    if scope == "line" and name not in _line_attrs(project, view):
        return "'{}' is not an attribute of a line of the view '{}'", (shown, view.key)
    if scope == "op" and name not in OP_ATTRS:
        return "'{}' is not an attribute of an operation", (shown,)
    if scope == "delta" and name != "change":
        return "'{}' is not a source (delta.change is)", (shown,)
    if scope == "field" and name not in {f.key for t in project.model.item_types for f in t.fields}:
        return "'{}' names a field that no item type of this project has", (shown,)
    if scope == "opfield" and name not in _op_fields(project):
        return "'{}' names a field that the operation type does not have", (shown,)
    return None


@dataclass
class Resolved:
    columns: dict[str, list[Column]]
    omitted: list[dict[str, str]]       # preset columns left out, with the reason


def resolve_mapping(project: Project, view: BomViewDef, preset: str, mapping: dict[str, Any], *,
                    delta: bool) -> Resolved:
    if preset not in PRESETS:
        raise refuse(fmt("The preset must be one of: {}", ", ".join(PRESETS)), "unknown_preset")
    problems: list[str] = []
    if not isinstance(mapping, dict):
        raise refuse("The column mapping must be an object", "invalid_mapping")
    for name in mapping:
        if name not in FILES:
            problems.append(fmt("'{}' is not a file of the handover ({})", str(name)[:40], ", ".join(FILES)))
    model_fields = {f.key for t in project.model.item_types for f in t.fields}
    out: dict[str, list[Column]] = {}
    omitted: list[dict[str, str]] = []
    for file in FILES:
        raw = mapping.get(file, [])
        if not isinstance(raw, list) or len(raw) > MAX_OVERRIDES:
            problems.append(fmt("{}: a list of at most {} column overrides is expected", file, MAX_OVERRIDES))
            continue
        overrides: dict[str, dict[str, Any]] = {}
        for entry in raw:
            if not isinstance(entry, dict) or set(entry) - {"id", "target", "source", "omit"}:
                problems.append(fmt("{}: an override has the keys id, target, source, omit", file))
                continue
            cid = entry.get("id")
            if not isinstance(cid, str) or not COLUMN_ID_RE.fullmatch(cid):
                problems.append(fmt("{}: a column id is lower case letters, digits and _ (at most 32)", file))
                continue
            if cid in overrides:
                problems.append(fmt("{}: the column '{}' is named twice", file, cid))
                continue
            overrides[cid] = entry
        columns: list[Column] = []
        base_ids = {c["id"] for c in PRESETS[preset][file]}
        for spec in PRESETS[preset][file]:
            ov = overrides.get(str(spec["id"]), {})
            if ov.get("omit") is True:
                continue
            needs = spec["needs"]
            if "source" not in ov and needs:
                if needs == "delta" and not delta:
                    omitted.append({"file": file, "column": str(spec["id"]), "reason": "no baseline given"})
                    continue
                if needs.startswith("field:") and needs[6:] not in model_fields:
                    omitted.append({"file": file, "column": str(spec["id"]),
                                    "reason": fmt("the model has no field '{}'", needs[6:])})
                    continue
            columns.append(Column(str(spec["id"]), ov.get("target", spec["target"]), ov.get("source", spec["source"])))
        for cid, ov in overrides.items():
            if cid in base_ids:
                continue
            if ov.get("omit") is True:
                continue
            if "target" not in ov or "source" not in ov:
                problems.append(fmt("{}: the new column '{}' needs a target and a source", file, cid))
                continue
            columns.append(Column(cid, ov["target"], ov["source"]))
        seen_targets: set[str] = set()
        for col in columns:
            if not isinstance(col.target, str) or not col.target.strip() or len(col.target) > MAX_TARGET \
                    or re.search(r"[\x00-\x1f]", col.target):
                problems.append(fmt("{}: the column '{}' needs a target name of 1 to {} characters", file, col.id,
                                    MAX_TARGET))
            elif col.target.strip().lower() in seen_targets:
                problems.append(fmt("{}: the target name '{}' is used twice", file, col.target.strip()[:40]))
            seen_targets.add(str(col.target).strip().lower())
            bad = check_source(project, view, file, col.source)
            if bad:
                problems.append(fmt("{}, column '{}': " + bad[0], file, col.id, *bad[1]))
            col.target = str(col.target).strip()
        out[file] = columns
    if problems:
        raise refuse("The column mapping is not valid", "invalid_mapping", problems, sources=source_help(project, view))
    return Resolved(out, omitted)


def preset_listing(project: Project, view: BomViewDef) -> dict[str, Any]:
    """Every preset with its columns for this model: ``available`` is false where a column would be left out."""
    model_fields = {f.key for t in project.model.item_types for f in t.fields}
    out: dict[str, Any] = {}
    for name, files in PRESETS.items():
        out[name] = {file: [{"id": c["id"], "target": c["target"], "source": c["source"],
                             "available": not (c["needs"] or "").startswith("field:")
                             or str(c["needs"])[6:] in model_fields} for c in cols] for file, cols in files.items()}
    return out


# --- rendering ------------------------------------------------------------------------------------------------------


@dataclass
class Ctx:
    item: Part
    change: str | None = None
    parent: Part | None = None
    line: Line | None = None
    position: str = ""
    op: Part | None = None
    unit_of: dict[str, str] = field(default_factory=dict)


def _item_attr(part: Part, name: str, unit_of: dict[str, str]) -> Any:
    if name == "base_unit":
        return unit_of.get(part.key, DEFAULT_UNIT)
    return getattr(part, name)


def evaluate(source: str, ctx: Ctx, project: Project) -> Any:
    if source.startswith("const:"):
        return source[6:]
    scope, _, name = source.partition(".")
    if scope == "item":
        return _item_attr(ctx.item, name, ctx.unit_of)
    if scope == "field":
        return ctx.item.fields.get(name)
    if scope == "parent":
        return getattr(ctx.parent, name) if ctx.parent else None
    if scope == "line":
        if name == "position":
            return ctx.position
        value = ctx.line.attrs.get(name) if ctx.line else None
        if name == "quantity":
            return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 1
        if name == "unit":
            return value or DEFAULT_UNIT
        return value
    if scope == "op" and ctx.op is not None:
        sem = project.model.semantics
        special = {"sequence": sem.operation_sequence_field, "work_center": sem.operation_work_center_field,
                   "setup_time": sem.operation_setup_time_field, "run_time": sem.operation_run_time_field}
        if name in special:
            return ctx.op.fields.get(special[name])
        return getattr(ctx.op, name)
    if scope == "opfield" and ctx.op is not None:
        return ctx.op.fields.get(name)
    if scope == "delta":
        return ctx.change or ""
    return None


def _plain(value: Any) -> Any:
    """A cell value: text, a number or ``None``."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and rollup.number(value) is None:
        return None  # a number no spreadsheet holds (inf, nan, hundreds of digits) is left empty, as in the BOM file
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, (list, tuple, set)):
        return ", ".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def format_number(value: int | float, decimal: str) -> str:
    text = str(value) if isinstance(value, int) else format(round(value, 6), "f").rstrip("0").rstrip(".") or "0"
    return text.replace(".", ",") if decimal == "comma" else text


Table = tuple[list[str], list[list[Any]]]


def csv_bytes(table: Table, decimal: str) -> bytes:
    """The table as CSV: UTF-8 without a byte order mark, ``,`` as delimiter (``;`` with a decimal comma), numbers
    formatted by ``decimal``, text formula-safe."""
    header, rows = table
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";" if decimal == "comma" else ",", lineterminator="\r\n")
    writer.writerow([xlsx_safe.escape_formula(h) for h in header])
    for row in rows:
        writer.writerow(["" if v is None else format_number(v, decimal) if isinstance(v, (int, float))
                         else xlsx_safe.escape_formula(v) for v in row])
    return buf.getvalue().encode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render(project: Project, columns: list[Column], contexts: list[Ctx]) -> Table:
    header = [c.target for c in columns]
    rows = [[_plain(evaluate(c.source, ctx, project)) for c in columns] for ctx in contexts]
    return header, rows


# --- the handover ---------------------------------------------------------------------------------------------------


@dataclass
class Handover:
    tables: dict[str, Table]
    manifest: dict[str, Any]
    unreleased: list[dict[str, str]]
    # the values the parts of this project hold in the model's marking field: what the file's marking is computed from
    marking_values: list[Any] = field(default_factory=list)


def _unreleased(parts: list[Part]) -> list[dict[str, str]]:
    seen: dict[str, dict[str, str]] = {}
    for p in parts:
        if not p.released and p.key not in seen:
            seen[p.key] = {"key": p.key, "state": p.state, "type": p.type_label}
    return sorted(seen.values(), key=lambda r: r["key"])


def build(db: Session, project: Project, user: User, root: Item, *, view: BomViewDef, preset: str,
          mapping: dict[str, Any], only_released: bool, since_baseline: str | None, effective: date | None) -> Handover:
    baseline = find_baseline(db, project, since_baseline, root) if since_baseline else None
    resolved = resolve_mapping(project, view, preset, mapping, delta=baseline is not None)
    cur = current_snapshot(db, project, root, view, effective, user)
    base = baseline_snapshot(db, project, baseline, root, view, effective) if baseline else None
    apply_erp_numbers(db, project, [cur, *([base] if base else [])])
    delta = compute_delta(cur, base) if base else None
    units = {**(base.units() if base else {}), **cur.units()}
    positions = {**(base.positions() if base else {}), **cur.positions()}

    material_rows: list[tuple[Part, str | None]] = []
    if delta is None:
        material_rows = [(p, None) for p in cur.parts.values()]
    else:
        material_rows = [(p, delta.materials[k]) for k, p in cur.parts.items() if k in delta.materials]
        material_rows += [(base.parts[k], "removed") for k, c in delta.materials.items() if c == "removed"]
    line_rows: list[tuple[Line, str | None, Snapshot]] = []
    if delta is None:
        line_rows = [(ln, None, cur) for ln in cur.lines]
    else:
        line_rows = [(ln, delta.lines[ln.link_id], cur) for ln in cur.lines if ln.link_id in delta.lines]
        line_rows += [(ln, "removed", base) for ln in base.lines if delta.lines.get(ln.link_id) == "removed"]
    op_rows: list[tuple[Op, str | None]] = []
    if delta is None or not base.ops_known:
        op_rows = [(o, None) for o in cur.ops]
    else:
        op_rows = [(o, delta.ops[o.link_id]) for o in cur.ops if o.link_id in delta.ops]
        op_rows += [(o, "removed") for o in base.ops if delta.ops.get(o.link_id) == "removed"]

    # what is released: every item that appears in a file (a removed row leaves the ERP, it need not be released)
    handed: list[Part] = [p for p, c in material_rows if c != "removed"]
    for ln, c, snap in line_rows:
        if c != "removed":
            handed += [snap.parts[ln.parent], snap.parts[ln.component]]
    for o, c in op_rows:
        if c != "removed":
            handed += [o.part, cur.parts[o.assembly]]
    unreleased = _unreleased(handed)
    if unreleased and only_released:
        listed = [f"{u['key']} ({u['state']})" for u in unreleased]
        raise refuse(fmt("{} item(s) are not released and cannot be handed over: {}", len(unreleased),
                         ", ".join(listed[:8]) + (" ..." if len(listed) > 8 else "")),
                     "unreleased_items", listed, items=unreleased[:500])

    tables: dict[str, Table] = {}
    tables["materials"] = render(project, resolved.columns["materials"],
                                 [Ctx(item=p, change=c, unit_of=units) for p, c in material_rows])
    tables["bom"] = render(project, resolved.columns["bom"], [
        Ctx(item=snap.parts[ln.component], parent=snap.parts[ln.parent], line=ln, change=c, unit_of=units,
            position=positions.get(ln.link_id, "")) for ln, c, snap in line_rows])
    routing_note = "included"
    if not routing_bound(project):
        routing_note = "omitted: the model binds no operations (semantics.operation_type and operation_link)"
    elif not op_rows:
        routing_note = "omitted: no operations found in the structure"
    else:
        if delta is not None and not base.ops_known:
            routing_note = "included in full: the baseline of a structure holds no operations, so there is no delta"
        snap_of = lambda o: cur if o.assembly in cur.parts else base  # noqa: E731
        tables["routing"] = render(project, resolved.columns["routing"], [
            Ctx(item=snap_of(o).parts[o.assembly], op=o.part, change=c, unit_of=units) for o, c in op_rows])

    warnings: list[str] = []
    twice: dict[tuple[str, str], int] = {}
    for ln, c, _ in line_rows:
        if c == "removed":
            continue
        k = (ln.parent, positions.get(ln.link_id, ""))
        twice[k] = twice.get(k, 0) + 1
    warnings += [fmt("Position {} is used twice under {}", pos, parent) for (parent, pos), n in sorted(twice.items())
                 if n > 1][:20]
    root_part = cur.parts[root.key]
    manifest: dict[str, Any] = {
        "project": project.key, "root": {"key": root.key, "title": root_part.title, "version": root_part.version},
        "view": view.key, "preset": preset, "only_released": only_released,
        "effective": effective.isoformat() if effective else None,
        "baseline": {"id": str(baseline.id), "name": baseline.name} if baseline else None,
        "counts": {"materials": len(tables["materials"][1]), "bom_lines": len(tables["bom"][1]),
                   "routing_operations": len(tables["routing"][1]) if "routing" in tables else 0},
        "delta": ({**delta.counts(), **({} if base.ops_known else {"operations": None})} if delta else None),
        "routing": routing_note,
        "unreleased": unreleased if not only_released else [],
        "omitted_columns": resolved.omitted,
        "columns": {f: [{"id": c.id, "target": c.target, "source": c.source} for c in cols]
                    for f, cols in resolved.columns.items() if f in tables},
        "warnings": warnings,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "ariadne_version": __version__,
    }
    mark_field = project.model.semantics.marking_field
    # the materials and the routing operations (items too) of the file, as of the baseline as well when there is a delta
    values = [p.fields.get(mark_field) for s in (cur, base) if s is not None
              for p in (*s.parts.values(), *(o.part for o in s.ops)) if p.project == project.key] if mark_field else []
    return Handover(tables, manifest, unreleased, values)


def _fixed_zip_times(workbook: bytes, stamp: datetime) -> bytes:
    """The workbook is a zip whose entries openpyxl stamps with the time of saving, and openpyxl sets the document's
    modification time to the same moment; give both a fixed value (the zip handover's date for the entries, the
    manifest's ``generated_at`` for the document), so the same data gives the same bytes."""
    out = io.BytesIO()
    modified = stamp.strftime("%Y-%m-%dT%H:%M:%SZ")
    with zipfile.ZipFile(io.BytesIO(workbook)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            fixed = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            fixed.compress_type = zipfile.ZIP_DEFLATED
            data = src.read(info.filename)
            if info.filename == "docProps/core.xml":
                data = re.sub(rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)",
                              lambda m: m.group(1) + modified.encode() + m.group(2), data)
            dst.writestr(fixed, data)
    return out.getvalue()


def package(handover: Handover, fmt: str, decimal: str, marking: Stamp | None = None
            ) -> tuple[bytes, str, dict[str, Any]]:
    """The files as a zip (``materials.csv``, ``bom.csv``, ``routing.csv``, ``manifest.json``) or as one workbook (a
    sheet per file). The manifest lists a SHA-256 per file; of a workbook's sheets it is the hash of the sheet's CSV
    rendering. Returns ``(content, media type, manifest)``."""
    manifest = dict(handover.manifest)
    manifest.update(format=fmt, decimal=decimal)
    if marking is not None:  # in the manifest and the workbook's header, footer and properties: never in a CSV row
        manifest["marking"] = marking.as_dict()
    rendered = {name: csv_bytes(table, decimal) for name, table in handover.tables.items()}
    manifest["files"] = {f"{name}.csv": {"sha256": sha256(data), "rows": len(handover.tables[name][1]),
                                         "bytes": len(data)} for name, data in rendered.items()}
    if fmt == "xlsx":
        manifest["files_note"] = "The hash of a sheet is the SHA-256 of its CSV rendering (decimal setting applied)."
        manifest["decimal_note"] = "Numbers are numeric cells in a workbook; the decimal setting applies to CSV files."
        from openpyxl import Workbook

        wb = Workbook()
        wb.remove(wb.active)
        for name, (header, rows) in handover.tables.items():
            ws = wb.create_sheet(name)
            ws.append([xlsx_safe.escape_cell(h) for h in header])
            for row in rows:
                ws.append([xlsx_safe.escape_cell(v) if v is not None else None for v in row])
            ws.freeze_panes = "A2"
        sheet = wb.create_sheet("manifest")
        for key, value in _flatten(manifest):
            sheet.append([xlsx_safe.escape_cell(key), xlsx_safe.escape_cell(value)])
        stamp_workbook(wb, marking)
        stamp = datetime.fromisoformat(manifest["generated_at"]).replace(tzinfo=None)
        wb.properties.created = wb.properties.modified = stamp  # not "now" at the moment of saving
        raw = io.BytesIO()
        wb.save(raw)
        return (_fixed_zip_times(raw.getvalue(), stamp),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", manifest)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in rendered.items():
            info = zipfile.ZipInfo(f"{name}.csv", date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
        info = zipfile.ZipInfo("manifest.json", date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    return out.getvalue(), "application/zip", manifest


def _flatten(value: Any, prefix: str = "") -> list[tuple[str, Any]]:
    if isinstance(value, dict):
        out: list[tuple[str, Any]] = []
        for k, v in value.items():
            out += _flatten(v, f"{prefix}.{k}" if prefix else str(k))
        return out
    if isinstance(value, list):
        return [(prefix, json.dumps(value, ensure_ascii=False))]
    return [(prefix, value)]


def preview(handover: Handover, decimal: str, rows: int = 5) -> dict[str, Any]:
    """What the user sees before downloading: counts, delta, what is not released, the columns and the first rows as
    they will be written."""
    out = {k: v for k, v in handover.manifest.items()}
    out["decimal"] = decimal
    out["files"] = {}
    for name, (header, body) in handover.tables.items():
        shown = [["" if v is None else format_number(v, decimal) if isinstance(v, (int, float)) else str(v)
                  for v in row] for row in body[:rows]]
        out["files"][f"{name}.csv"] = {"rows": len(body), "header": header, "sample": shown}
    return out


# --- ERP numbers back -----------------------------------------------------------------------------------------------

KEY_HEADERS = ("key", "ariadne key", "ariadne_key", "item key", "item_key")
NUMBER_HEADERS = ("erp_number", "erp number", "erp material number", "erp_material_number", "material number",
                  "material_number")


def read_numbers_file(filename: str, content: bytes) -> list[tuple[int, str, str]]:
    """``(row, key, erp number)`` of every data row of a CSV or Excel file with the columns ``key`` and
    ``erp_number``. A file that cannot be read, has no such columns or too many rows is refused."""
    kind = xlsx_safe.detect_format(filename, content)
    if kind == "json":
        raise xlsx_safe.refuse("wrong_format", "Only .xlsx or .csv files can be imported here")
    if kind == "csv":
        records = xlsx_safe.read_csv(content, max_rows=MAX_NUMBERS_ROWS)
    else:
        wb = xlsx_safe.open_workbook(content)
        try:
            ws = xlsx_safe.sheet_by_name(wb, "erp_numbers") or wb.worksheets[0]
            records = xlsx_safe.sheet_rows(ws, max_rows=MAX_NUMBERS_ROWS)
        finally:
            wb.close()
    if not records:
        raise refuse("The file is empty", "empty_file")
    header = [xlsx_safe.clean_text(c).lower() for c in records[0][1]]
    try:
        key_col = next(i for i, h in enumerate(header) if h in KEY_HEADERS)
        number_col = next(i for i, h in enumerate(header) if h in NUMBER_HEADERS)
    except StopIteration:
        raise refuse("The file needs the columns 'key' and 'erp_number'", "missing_columns") from None
    out = []
    for n, cells in records[1:]:
        padded = [*cells, *([""] * (max(key_col, number_col) + 1 - len(cells)))]
        out.append((n, xlsx_safe.clean_text(padded[key_col]), xlsx_safe.clean_text(padded[number_col])))
    return out


@dataclass
class NumbersPlan:
    rows: list[dict[str, Any]]            # {row, key, title, erp_number, action}
    assignments: list[tuple[Item, str]]   # what an apply writes

    def summary(self) -> dict[str, int]:
        return {"rows": len(self.rows), "assigned": len(self.assignments),
                "unchanged": sum(1 for r in self.rows if r["action"] == "unchanged")}


def plan_numbers(db: Session, project: Project, records: list[tuple[int, str, str]]) -> NumbersPlan:
    """Check the whole file against the project before anything is written. Any problem refuses the file: an unknown or
    foreign key (the same answer for both), an invalid or missing number, a key or a number twice in the file, a
    number another item already has, an item that already has a different number."""
    problems: list[tuple[int, str, str, str, tuple]] = []   # row, key, code, message template, further parts
    keys = {k.upper() for _, k, _ in records if k}
    items = {i.key: i for i in db.execute(select(Item).where(
        Item.project_id == project.id, Item.key.in_(keys), Item.deleted_at.is_(None))).scalars()} if keys else {}
    taken: dict[str, uuid.UUID] = {}
    have: dict[uuid.UUID, str] = {}
    refs = db.execute(select(ExternalRef.item_id, ExternalRef.external_id).where(
        ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM, ExternalRef.kind == KIND)).all()
    for item_id, number in refs:
        taken[number.upper()] = item_id   # numbers are compared without regard to case
        have.setdefault(item_id, number)
    seen_keys: dict[str, int] = {}
    seen_numbers: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    assignments: list[tuple[Item, str]] = []
    for n, raw_key, number in records:
        key = raw_key.strip().upper()
        if not key or not number:
            problems.append((n, key, "incomplete", "Row {}: {} - the key and the ERP number are both needed", ()))
            continue
        item = items.get(key)
        if item is None:
            problems.append((n, key, "unknown_key", "Row {}: {} - no such item in this project", ()))
            continue
        if not NUMBER_RE.fullmatch(number):
            problems.append((n, key, "invalid_number", "Row {}: {} - the ERP number must be 1 to 40 letters, digits, "
                             "'.', '_', '-' or '/' and start with a letter or digit", ()))
            continue
        if key in seen_keys:
            problems.append((n, key, "duplicate_key", "Row {}: {} - the key is in the file twice (first in row {})",
                             (seen_keys[key],)))
            continue
        seen_keys[key] = n
        if number.upper() in seen_numbers:
            problems.append((n, key, "duplicate_number", "Row {}: {} - the ERP number is also used for {} in this "
                             "file", (seen_numbers[number.upper()],)))
            continue
        seen_numbers[number.upper()] = key
        owner = taken.get(number.upper())
        if owner is not None and owner != item.id:
            other = db.execute(select(Item.key).where(Item.id == owner)).scalar_one_or_none() or "another item"
            problems.append((n, key, "number_taken", "Row {}: {} - the ERP number is already used by {}", (other,)))
            continue
        existing = have.get(item.id)
        if existing is not None and existing != number:
            problems.append((n, key, "number_differs", "Row {}: {} - the item already has the ERP number {}; remove "
                             "it on the item first", (existing,)))
            continue
        action = "unchanged" if existing == number else "assign"
        rows.append({"row": n, "key": key, "title": item.title, "erp_number": number, "action": action})
        if action == "assign":
            assignments.append((item, number))
    if problems:
        texts = [fmt(t, n, k or "-", *more) for n, k, _, t, more in problems]
        raise refuse(fmt("The file is refused: {} problem(s), nothing was changed", len(problems)),
                     "erp_numbers_refused", texts,
                     rows=[{"row": n, "key": k, "problem": code} for n, k, code, _, _ in problems[:200]],
                     problem_count=len(problems))
    return NumbersPlan(rows, assignments)


def apply_numbers(db: Session, project: Project, user: User, plan: NumbersPlan) -> None:
    for item, number in plan.assignments:
        db.add(ExternalRef(project_id=project.id, item_id=item.id, system=SYSTEM, kind=KIND, external_id=number,
                           title=f"ERP {number}", status="assigned", data={"source": "erp_numbers"},
                           created_by=user.id))
    db.flush()
