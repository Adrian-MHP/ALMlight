"""Derive a structure by reference (docs/12, ADR-0047): a new structure over the **same items**.

A new root item is created and its lines point at the items of an existing structure - no item is copied. ``copy``
keeps the hierarchy (the lines of every assembly are repeated in the target view's link type), ``flat`` puts every leaf
item below the new root with its total quantity, which is how a manufacturing structure usually starts. Then the new
structure is reorganised like any other (move per view, structure import per view).

A dry run (the default) computes the same plan and answers with counts, the first lines and the problems it found; it
writes and audits nothing. An apply that has a problem is refused as a whole - nothing is created."""

from __future__ import annotations

import math
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user
from almlight.core.errors import ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.bom import rollup
from almlight.modules.bom import router as bom_router
from almlight.modules.bom.views import resolve_view
from almlight.modules.identity.models import User
from almlight.modules.items import service as items_svc
from almlight.modules.items.fields import normalize_fields
from almlight.modules.items.lifecycle import is_frozen
from almlight.modules.items.models import Item
from almlight.modules.links import service as links_svc
from almlight.modules.links.models import Link
from almlight.modules.projects.access import get_project
from almlight.modules.projects.metamodel import LinkTypeDef
from almlight.modules.projects.models import Project

router = APIRouter(prefix="/projects/{project_key}", tags=["product structure"])
MAX_LINES = 5_000  # lines one derivation may create
PREVIEW_LINES = 40


class RootIn(BaseModel):
    type: str = Field(description="Item type of the new root (e.g. a manufacturing assembly)")
    title: str
    fields: dict[str, Any] = Field(default_factory=dict)


class MapIn(BaseModel):
    link: str = Field(description="A link type that is not structural: each item of the source structure is replaced "
                      "by the one item it is linked to by this type (a serial unit by its catalogue item)")
    direction: Literal["out", "in"] = Field(default="out", description="out: the link starts at the source item; "
                                            "in: it ends there")


class DeriveIn(BaseModel):
    target_view: str = Field(description="The structure view the new lines belong to")
    root: RootIn
    mode: Literal["copy", "flat"] = Field(description="copy: keep the hierarchy; flat: all leaf items with their "
                                          "total quantities directly below the new root")
    source_view: str | None = Field(default=None, description="The view of the structure to derive from (default: "
                                    "the default view)")
    map_through: MapIn | None = Field(default=None, description="Replace the items of the source structure by the "
                                      "items they link to")
    dry_run: bool = Field(default=True, description="True (default): only the preview; nothing is written")


class Line:
    """One planned line: ``parent`` is None for a line directly below the new root."""

    def __init__(self, parent: Item | None, child: Item, attributes: dict[str, Any], applicability: str | None):
        self.parent, self.child, self.attributes, self.applicability = parent, child, attributes, applicability
        self.link_type: LinkTypeDef | None = None
        self.sources: set[str] = set()  # the items of the source structure this line stands for (more than one: merged)


def _carry(attrs: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in (attrs or {}).items() if v not in (None, "")}


# --- mapping through a link ----------------------------------------------------------------------------------------


class Mapping:
    """Each item of the source structure replaced by the one item it links to (``map_through``): a serial unit by its
    catalogue item, an analysed part by its design item. Only items of this project count as targets; a target in
    another project is neither used nor named - the item is skipped and counted."""

    def __init__(self, link: str, direction: str):
        self.link, self.direction = link, direction
        self.target: dict[uuid.UUID, Item] = {}
        self.unmapped: dict[uuid.UUID, Item] = {}
        self.redacted: dict[uuid.UUID, Item] = {}
        self.ambiguous: dict[uuid.UUID, tuple[Item, list[str], int]] = {}

    def lookup(self, item: Item) -> tuple[Item | None, str]:
        if item.id in self.target:
            return self.target[item.id], "ok"
        if item.id in self.ambiguous:
            return None, "ambiguous"
        return None, "redacted" if item.id in self.redacted else "unmapped"


def resolve_mapping(db: Session, project: Project, items: list[Item], link: str, direction: str) -> Mapping:
    mapping = Mapping(link, direction)
    by_id = {i.id: i for i in items}
    if not by_id:
        return mapping
    near, far = (Link.source_id, Link.target_id) if direction == "out" else (Link.target_id, Link.source_id)
    pairs = db.execute(select(near, far).where(Link.type_key == link, Link.deleted_at.is_(None),
                                               near.in_(list(by_id)))).all()
    ends = {i.id: i for i in db.execute(select(Item).where(Item.id.in_({p[1] for p in pairs}),
                                                           Item.deleted_at.is_(None))).scalars()}
    local: dict[uuid.UUID, dict[uuid.UUID, Item]] = {}
    outside: dict[uuid.UUID, set[uuid.UUID]] = {}
    for src, dst in pairs:
        end = ends.get(dst)
        if end is None:
            continue
        if end.project_id == project.id:
            local.setdefault(src, {})[end.id] = end
        else:
            outside.setdefault(src, set()).add(end.id)
    for iid, item in by_id.items():
        near_here, far_here = local.get(iid, {}), outside.get(iid, set())
        if len(near_here) + len(far_here) > 1:
            keys = sorted(t.key for t in near_here.values())
            mapping.ambiguous[iid] = (item, keys, len(far_here))
        elif near_here:
            mapping.target[iid] = next(iter(near_here.values()))
        elif far_here:
            mapping.redacted[iid] = item
        else:
            mapping.unmapped[iid] = item
    return mapping


# --- the plan --------------------------------------------------------------------------------------------------------


class Node:
    """A line of the source structure that stands for ``target`` below the nearest mapped ancestor's target."""

    def __init__(self, parent: Item | None, target: Item, source: Item, row: dict[str, Any], above: int | None):
        self.parent, self.target, self.source, self.row, self.above = parent, target, source, row, above
        self.has_below = False  # a node below it stands for an item as well: it is not a leaf of the new structure


def _lift(rows: list[dict[str, Any]], mapping: Mapping | None, stats: dict[str, int]) -> list[Node]:
    """Walk the rows (levels) and give every readable line its target; lines without one are passed over, their children
    attach to the nearest ancestor that has one, a line that maps to the target of that ancestor adds nothing."""
    nodes: list[Node] = []
    stack: list[tuple[int, Item | None, int | None]] = []  # level, target of the nearest mapped ancestor, its node
    for r in rows:
        while stack and stack[-1][0] >= r["level"]:
            stack.pop()
        eff, above = (stack[-1][1], stack[-1][2]) if stack else (None, None)
        if r.get("redacted"):
            stats["hidden"] += 1
            continue
        item: Item = r["_item"]
        target, status = (item, "ok") if mapping is None else mapping.lookup(item)
        if status != "ok":
            stack.append((r["level"], eff, above))
            continue
        if eff is not None and target.id == eff.id:  # the same item as the one above it: no line to itself
            stats["same_as_parent"] += 1
            stack.append((r["level"], eff, above))
            continue
        nodes.append(Node(eff, target, item, r, above))
        if above is not None:
            nodes[above].has_below = True
        stack.append((r["level"], target, len(nodes) - 1))
    return nodes


def _plan_copy(nodes: list[Node], db: Session, project_id: uuid.UUID, stats: dict[str, int], problems: list[str]
               ) -> list[Line]:
    """The lines of the source structure, once each (an assembly used twice has the same lines both times); lines that
    land on the same target below the same target are one line with the quantities added. The lines below an item of
    another project stay that project's own (a line is owned by its source): they are counted."""
    link_ids = [uuid.UUID(n.row["link_id"]) for n in nodes if n.row.get("link_id")]
    links = {lk.id: lk for lk in db.execute(select(Link).where(Link.id.in_(link_ids))).scalars()} if link_ids else {}
    lines: dict[tuple[uuid.UUID | None, uuid.UUID], Line] = {}
    seen: set[tuple[str, uuid.UUID | None]] = set()
    for n in nodes:
        if n.parent is not None and n.parent.project_id != project_id:
            stats["foreign"] += 1
            continue
        link = links.get(uuid.UUID(n.row["link_id"]))
        once = (n.row["link_id"], n.parent.id if n.parent else None)
        if link is None or once in seen:
            continue
        seen.add(once)
        attrs = _carry(link.attributes)
        key = (n.parent.id if n.parent else None, n.target.id)
        line = lines.get(key)
        if line is None:
            line = lines[key] = Line(n.parent, n.target, attrs, link.applicability)
            line.sources.add(n.source.key)
            continue
        line.sources.add(n.source.key)
        stats["merged"] += 1
        _add_up(line, attrs, link.applicability, problems)
    return list(lines.values())


def _add_up(line: Line, attrs: dict[str, Any], applicability: str | None, problems: list[str]) -> None:
    """Merge a second line of the source into ``line``: quantities add up, a different unit is a problem."""
    name = f"{line.parent.key if line.parent else 'the new root'} -> {line.child.key}"
    if (line.attributes.get("unit") or None) != (attrs.get("unit") or None):
        problems.append(f"The lines {name} merge, but have different units "
                        f"({line.attributes.get('unit') or '-'}, {attrs.get('unit') or '-'}): the quantities cannot be "
                        "added up")
        return
    if (line.applicability or None) != (applicability or None):
        problems.append(f"The lines {name} merge, but have different variant conditions")
        return
    first, second = rollup.number(line.attributes.get("quantity")), rollup.number(attrs.get("quantity"))
    total = (1.0 if first is None else first) + (1.0 if second is None else second)  # a line without quantity is one
    if not math.isfinite(total):
        problems.append(f"The quantity of {name} does not fit a number")
        return
    line.attributes["quantity"] = int(total) if total.is_integer() and abs(total) < 1e15 else total


def _plan_flat(nodes: list[Node], stats: dict[str, int], problems: list[str]) -> list[Line]:
    """Every leaf target once, below the root, with the sum of the total quantities of the lines it stands for."""
    order: list[uuid.UUID] = []
    total: dict[uuid.UUID, float] = {}
    units: dict[uuid.UUID, set[str]] = {}
    applic: dict[uuid.UUID, set[str | None]] = {}
    items: dict[uuid.UUID, Item] = {}
    sources: dict[uuid.UUID, set[str]] = {}
    broken: set[uuid.UUID] = set()
    for n in nodes:
        if n.has_below:
            continue
        item, r = n.target, n.row
        if item.id not in items:
            order.append(item.id)
            items[item.id] = item
        quantity = r.get("total_quantity")
        total[item.id] = total.get(item.id, 0.0) + (quantity if quantity is not None else math.inf)
        if quantity is None or not math.isfinite(total[item.id]):
            broken.add(item.id)
        units.setdefault(item.id, set()).add(str(r.get("unit") or ""))
        applic.setdefault(item.id, set()).add(r.get("line_applicability") or None)
        sources.setdefault(item.id, set()).add(n.source.key)
    lines = []
    for iid in order:
        item = items[iid]
        if iid in broken:
            problems.append(f"The quantity of {item.key} does not fit a number")
            continue
        if len(units[iid]) > 1:
            used = ", ".join(sorted(u or "-" for u in units[iid]))
            problems.append(f"{item.key} is used with different units ({used}): the quantities cannot be added up")
            continue
        if len(applic[iid]) > 1:
            problems.append(f"{item.key} is used under different variant conditions: a flat structure cannot keep them "
                            "apart (use mode copy)")
            continue
        unit = next(iter(units[iid])) or None
        qty = round(total[iid], 6)
        attrs: dict[str, Any] = {"quantity": int(qty) if qty.is_integer() and abs(qty) < 1e15 else qty}
        if unit:
            attrs["unit"] = unit
        line = Line(None, item, attrs, next(iter(applic[iid])))
        line.sources = sources[iid]
        stats["merged"] += len(sources[iid]) > 1
        lines.append(line)
    return lines


def _check(db: Session, project: Project, user: User, lines: list[Line], root_type: str, target_links: list[str]
           ) -> tuple[list[str], int]:
    """Choose the link type of every line and check what ``create_link`` would check; returns (problems, existing)."""
    problems: list[str] = []
    existing = 0
    model = project.model
    for line in lines:
        parent_type = line.parent.type_key if line.parent else root_type
        parent_key = line.parent.key if line.parent else "the new root"
        try:
            type_key = items_svc._structural_type_for(project, parent_type, line.child.type_key, target_links)
        except ValidationFailed:
            problems.append(f"No link type of the target view allows {parent_type} -> {line.child.type_key} "
                            f"({parent_key} -> {line.child.key})")
            continue
        lt = model.link_type(type_key)
        line.link_type = lt
        lost = sorted(k for k in line.attributes if k not in {a.key for a in lt.attributes})
        if lost:
            problems.append(f"The link type '{lt.label}' has no attribute {', '.join(lost)}: the line {parent_key} -> "
                            f"{line.child.key} would lose its value")
            continue
        if line.parent is not None:
            if is_frozen(project, line.parent) and not lt.editable_on_frozen_source:
                problems.append(f"{line.parent.key} is frozen: lines of type '{lt.label}' below it cannot be added")
                continue
            if db.execute(select(Link.id).where(Link.type_key == type_key, Link.source_id == line.parent.id,
                                                Link.target_id == line.child.id, Link.deleted_at.is_(None))).first():
                existing += 1
                line.link_type = None  # already a line of the target view: left as it is
                continue
            if lt.acyclic and links_svc._creates_cycle(db, type_key, line.parent.id, line.child.id):
                problems.append(f"{line.child.key} below {line.parent.key} would make {line.child.key} contain itself")
    return problems, existing


def _mapping_out(mapping: Mapping, lines: list[Line], stats: dict[str, int]) -> dict[str, Any]:
    """What the mapping did, for the preview: counts and the first examples (an item of another project is only
    counted)."""
    return {
        "link": mapping.link, "direction": mapping.direction, "mapped": len(mapping.target),
        "unmapped": len(mapping.unmapped), "ambiguous": len(mapping.ambiguous), "redacted": len(mapping.redacted),
        "same_as_parent": stats["same_as_parent"], "merged": stats["merged"],
        "unmapped_items": sorted(i.key for i in mapping.unmapped.values())[:20],
        "ambiguous_items": [{"item": i.key, "targets": keys, "outside": out}
                            for i, keys, out in list(mapping.ambiguous.values())[:20]],
        "merged_into": [{"target": ln.child.key, "sources": sorted(ln.sources)}
                        for ln in lines if len(ln.sources) > 1][:20]}


@router.post("/items/{item_key}/derive-structure", summary="Derive a new structure over the same items (copy or flat); "
             "a dry run by default")
def derive_structure(project_key: str, item_key: str, body: DeriveIn, user: User = Depends(current_user),
                     db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "contributor")
    result = run(db, project, user, item_key, body)
    if not body.dry_run:
        db.commit()
    return result


def run(db: Session, project: Project, user: User, item_key: str, body: DeriveIn) -> dict[str, Any]:
    """The derivation itself (no commit): a preview for a dry run, else the new root and its lines."""
    source = items_svc.get_item(db, project, item_key)
    target = resolve_view(project, body.target_view)
    source_view = resolve_view(project, body.source_view)
    root_type = items_svc.item_type(project, body.root.type)
    title = items_svc._clean_title(body.root.title)
    normalize_fields(db, root_type.fields, body.root.fields, apply_defaults=True)  # a bad field is refused up front

    rows = bom_router.bom_rows(db, project, source, viewer=user, view=source_view, keep_items=True)
    if len(rows) >= bom_router.MAX_ROWS:
        raise ValidationFailed(f"{source.key} has more than {bom_router.MAX_ROWS} lines: too large to derive from",
                               {"limit": bom_router.MAX_ROWS})
    problems: list[str] = []
    stats = {"hidden": 0, "foreign": 0, "same_as_parent": 0, "merged": 0}
    mapping = None
    if body.map_through:
        mapped = project.model.link_type(body.map_through.link)
        if mapped is None:
            raise ValidationFailed(f"Unknown link type '{body.map_through.link}' to map through")
        if mapped.structural:
            raise ValidationFailed("map_through needs a link type that is not structural")
        seen_items = {r["_item"].id: r["_item"] for r in rows if not r.get("redacted")}
        mapping = resolve_mapping(db, project, list(seen_items.values()), mapped.key, body.map_through.direction)
        for item, keys, outside in mapping.ambiguous.values():
            shown = ", ".join(keys) + (f" and {outside} more outside this project" if outside else "")
            problems.append(f"{item.key} maps to more than one item ({shown}): nothing is guessed")
    nodes = _lift(rows, mapping, stats)
    if body.mode == "flat":
        lines = _plan_flat(nodes, stats, problems)
    else:
        lines = _plan_copy(nodes, db, project.id, stats, problems)
    if len(lines) > MAX_LINES:
        raise ValidationFailed(f"The new structure would have more than {MAX_LINES} lines", {"limit": MAX_LINES})
    if not lines:
        problems.append(f"{source.key} has no lines in the view '{source_view.key}' to derive from")
    check, existing = _check(db, project, user, lines, root_type.key, list(target.links))
    problems += check
    to_create = [ln for ln in lines if ln.link_type is not None]
    counts = {"lines": len(to_create), "items": len({ln.child.id for ln in lines}), "existing": existing,
              "hidden": stats["hidden"], "foreign": stats["foreign"]}
    preview = [{"parent": ln.parent.key if ln.parent else None, "key": ln.child.key, "title": ln.child.title,
                "quantity": ln.attributes.get("quantity"), "unit": ln.attributes.get("unit"),
                "link_type": ln.link_type.key if ln.link_type else None} for ln in lines[:PREVIEW_LINES]]
    result: dict[str, Any] = {
        "dry_run": body.dry_run, "source": source.key, "source_view": source_view.key, "target_view": target.key,
        "mode": body.mode, "root": {"type": root_type.key, "title": title, "key": None}, "counts": counts,
        "problems": problems[:50], "problem_count": len(problems), "preview": preview}
    if mapping is not None:
        result["mapping"] = _mapping_out(mapping, lines, stats)
    if body.dry_run:
        return result
    if problems:
        raise ValidationFailed(f"The structure cannot be derived: {problems[0]}"
                               + (f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""),
                               {"problems": problems[:50], "problem_count": len(problems)})
    root = items_svc.create_item(db, project, user, type_key=root_type.key, title=title, fields=body.root.fields)
    for ln in to_create:
        links_svc.create_link(db, project, user, type_key=ln.link_type.key, source=ln.parent or root, target=ln.child,
                              attributes=ln.attributes, applicability=ln.applicability)
    audit.record(db, actor=user, action="structure.derived", entity_type="item", entity_id=root.id,
                 project_id=project.id, related_ids=[root.id, source.id],
                 summary=f"Derived the structure {root.key} ({target.label}) from {source.key} ({source_view.label}), "
                         f"{body.mode}: {len(to_create)} lines over the same items",
                 details={"root": root.key, "source": source.key, "source_view": source_view.key,
                          "target_view": target.key, "mode": body.mode, **counts,
                          **({"map_through": f"{mapping.link}:{mapping.direction}"} if mapping else {})})
    result["root"]["key"] = root.key
    result["dry_run"] = False
    return result
