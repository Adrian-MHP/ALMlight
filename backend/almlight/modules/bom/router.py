"""Product structure as a bill of materials: multi-level BOM with quantities, find numbers and effectivity, model-driven
field columns and roll-up of numeric fields (``rollup.py``), exports, and where-used (also across projects that reuse
an element)."""

from __future__ import annotations

import csv
import io
import math
import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.core.errors import ValidationFailed
from almlight.modules.bom import rollup
from almlight.modules.bom.views import resolve_view, views_out
from almlight.modules.identity.models import User
from almlight.modules.io.xlsx_safe import escape_cell, escape_formula
from almlight.modules.items import service as items_svc
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects import marking
from almlight.modules.projects.access import Viewer, get_project, may_read, project_role, redacted_ref
from almlight.modules.projects.metamodel import BomViewDef
from almlight.modules.projects.models import Project

router = APIRouter(prefix="/projects/{project_key}", tags=["product structure"])
MAX_ROWS = 20_000


def _effective(attrs: dict[str, Any], on: date | None) -> bool:
    if on is None:
        return True
    start, end = attrs.get("effective_from"), attrs.get("effective_to")
    try:
        if start and date.fromisoformat(str(start)[:10]) > on:
            return False
        if end and date.fromisoformat(str(end)[:10]) < on:
            return False
    except ValueError:
        return True
    return True


def bom_rows(db: Session, project: Project, root: Item, effective: date | None = None, *,
             viewer: Viewer, view: BomViewDef | None = None, keep_items: bool = False) -> list[dict[str, Any]]:
    """The multi-level BOM below ``root`` along the link types of ``view`` (default: the project's default view; a model
    without ``bom_views`` has one view over every structural link type). A line whose item lies in a project ``viewer``
    cannot read stays as a line (level, quantities of the parent's own link) but is only {project, redacted}; nothing
    below it is followed. ``keep_items`` adds the readable line's ``Item`` as ``_item`` (for the structure compare,
    which reads the fields of the items; never serialised)."""
    structural = list((view or project.model.bom_view(None)).links)
    shown = [f.key for f, _ in project.model.bom_fields()]
    summed = project.model.semantics.bom_rollup_fields
    rows: list[dict[str, Any]] = []
    projects: dict[uuid.UUID, Project] = {project.id: project}

    def proj(pid: uuid.UUID) -> Project:
        if pid not in projects:
            projects[pid] = db.get(Project, pid)
        return projects[pid]

    def walk(parent: Item, level: int, path: list[str], qty: float, seen: frozenset) -> None:
        links = db.execute(
            select(Link, Item).join(Item, Item.id == Link.target_id)
            .where(Link.source_id == parent.id, Link.type_key.in_(structural), Link.deleted_at.is_(None),
                   Item.deleted_at.is_(None)).order_by(Link.position.nulls_last(), Item.key)
        ).all()
        for link, child in links:
            if child.id in seen or len(rows) >= MAX_ROWS:
                continue
            attrs = link.attributes or {}
            if not _effective(attrs, effective):
                continue
            q = rollup.number(attrs.get("quantity"))
            q = 1.0 if q is None else q
            product = qty * q
            total_quantity = round(product, 6) if math.isfinite(product) else None  # None: it does not fit a number
            if not may_read(db, viewer, child.project_id, project):
                rows.append({"level": level, **redacted_ref(db, child.project_id), "quantity": attrs.get("quantity"),
                             "unit": attrs.get("unit"), "find_number": attrs.get("find_number"),
                             "total_quantity": total_quantity, "link_id": str(link.id), "has_children": False})
                continue
            p = proj(child.project_id)
            wf = p.model.workflow_for(child.type_key)
            st = wf.state(child.state) if wf else None
            t = p.model.item_type(child.type_key)
            rows.append({
                "level": level, "path": "/".join([*path, child.key]), "key": child.key, "project": p.key,
                "type": child.type_key, "type_label": t.label if t else child.type_key, "title": child.title,
                "revision": child.revision, "version": child.version_label, "state": st.label if st else child.state,
                "state_category": st.category if st else None, "quantity": attrs.get("quantity"),
                "unit": attrs.get("unit"), "find_number": attrs.get("find_number"),
                "effective_from": attrs.get("effective_from"), "effective_to": attrs.get("effective_to"),
                "total_quantity": total_quantity, "link_id": str(link.id),
                "line_applicability": link.applicability,
                "part_number": child.fields.get("part_number"), "supplier": child.fields.get("supplier"),
                "link_type": link.type_key, "fields": {k: child.fields.get(k) for k in shown},
                "_own": {k: child.fields.get(k) for k in summed},  # read by rollup.apply, which removes it
                "has_children": False, **({"_item": child} if keep_items else {}),
            })
            idx = len(rows) - 1
            before = len(rows)
            walk(child, level + 1, [*path, child.key], product, seen | {child.id})
            rows[idx]["has_children"] = len(rows) > before

    walk(root, 1, [root.key], 1.0, frozenset({root.id}))
    return rows


# The columns of the BOM file. The first block is the layout the structure import reads (``modules/io/
# structure_import.py``): a file exported here and imported below the same root is "unchanged". The field columns
# (``semantics.bom_columns``, named by the item field key) are read back as item fields, so they round-trip too. The
# rest is for the reader of the sheet and is ignored on import; a roll-up column is ``rollup.<field>`` (the dot keeps
# it apart from every field key).
LINE_COLUMNS = [("line.find_number", "find_number"), ("line.quantity", "quantity"), ("line.unit", "unit"),
                ("line.effective_from", "effective_from"), ("line.effective_to", "effective_to"),
                ("line.applicability", "line_applicability")]
INFO_COLUMNS = ["type_label", "version", "state", "total_quantity"]
INFO_COLUMNS_LAST = ["project", "path"]
ROLLUP_PARTS = (("", "total"), (".delta", "delta"), (".incomplete", "incomplete"))


def _cell(value: Any) -> Any:
    """A table cell: a number that is not a finite double (inf, nan, an integer of hundreds of digits) is left empty -
    a spreadsheet cannot hold it, and a file with ``inf`` in it is no file to import again."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        number = rollup.number(value)
        if number is None:
            return None
        return int(number) if isinstance(value, float) and number.is_integer() and abs(number) < 1e15 else value
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return value


def export_layout(rows: list[dict[str, Any]], project: Project) -> tuple[list[str], list[list[Any]]]:
    """The BOM as a table in the import layout: ``level, key, type, title, line.*``, the information columns, the
    field columns of the model and, where the model sums fields, ``rollup.<field>`` (the sum per piece), ``.delta``
    (measured minus sum) and ``.incomplete`` for each of them. A line of another project is written ``PROJ:KEY`` (a
    reference-only line on import) and, like a line the reader cannot see (empty key), has no lines below it in the
    file: the import cannot place anything below a reference."""
    fields = [f.key for f, _ in project.model.bom_fields()]
    summed = project.model.semantics.bom_rollup_fields
    header = ["level", "key", "type", "title", *(c for c, _ in LINE_COLUMNS), *INFO_COLUMNS, *fields,
              *INFO_COLUMNS_LAST, *(f"rollup.{n}{suffix}" for n in summed for suffix, _ in ROLLUP_PARTS)]
    table: list[list[Any]] = []
    cut_below: int | None = None
    for r in rows:
        if cut_below is not None and r["level"] > cut_below:
            continue
        cut_below = None
        foreign = bool(r.get("redacted")) or (r.get("project") not in (None, project.key))
        if foreign:
            cut_below = r["level"]
        key = r.get("key")
        if key and foreign:
            key = f"{r['project']}:{key}"
        cells = [_cell(r.get(src)) for _, src in LINE_COLUMNS]
        shown = r.get("fields") or {}
        rolled = r.get("rollup") or {}
        sums: list[Any] = []
        for n in summed:
            entry = rolled.get(n) or {}
            sums += [entry.get("total"), entry.get("delta"), "yes" if entry.get("incomplete") else None]
        table.append([r.get("level"), key, r.get("type"), r.get("title"), *cells, *(r.get(c) for c in INFO_COLUMNS),
                      *(_cell(shown.get(k)) for k in fields), *(r.get(c) for c in INFO_COLUMNS_LAST), *sums])
    return header, table


def totals_table(project: Project, totals: dict[str, dict[str, Any]]) -> list[list[Any]]:
    """The totals of the whole structure, one line per summed field (a sheet of its own in the Excel export)."""
    labels = {f.key: f.label for f, _ in project.model.bom_fields()}
    return [[labels.get(n, n), n, t["value"], t["incomplete_lines"], t["hidden_lines"]] for n, t in totals.items()]


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        raise ValidationFailed("effective must be a date (YYYY-MM-DD)") from None


@router.get("/items/{item_key}/bom", summary="Multi-level bill of materials (quantities, find numbers, effectivity)")
def bom(project_key: str, item_key: str, effective: str | None = None, user: User = Depends(current_user),
        db: Session = Depends(get_db), view: str | None = None) -> dict[str, Any]:
    project = get_project(db, project_key, user)
    root = items_svc.get_item(db, project, item_key)
    on = _parse_date(effective)
    chosen = resolve_view(project, view)
    rows = bom_rows(db, project, root, on, viewer=user, view=chosen)
    sums = rollup.apply(rows, project.model.semantics.bom_rollup_fields)
    leaves: dict[str, float | None] = {}
    for r in rows:
        if not r["has_children"] and not r.get("redacted"):
            have = leaves.get(r["key"], 0)
            leaves[r["key"]] = None if have is None or r["total_quantity"] is None else \
                rollup.finite(have + r["total_quantity"])
    return {"root": {"key": root.key, "title": root.title, "version": root.version_label},
            "view": chosen.key, "views": views_out(project),
            "effective": on.isoformat() if on else None, "columns": rollup.columns(project.model), "rows": rows,
            "totals": sums,
            "leaf_totals": [{"key": k, "total_quantity": v} for k, v in sorted(leaves.items())]}


@router.get("/items/{item_key}/bom.{fmt}", summary="BOM export (csv or xlsx)")
def bom_export(project_key: str, item_key: str, fmt: str, effective: str | None = None,
               user: User = Depends(current_user), db: Session = Depends(get_db), view: str | None = None,
               locale: str = Depends(ui_locale)) -> Response:
    if fmt not in ("csv", "xlsx"):
        raise ValidationFailed("format must be csv or xlsx")
    project = get_project(db, project_key, user)
    root = items_svc.get_item(db, project, item_key)
    on = _parse_date(effective)
    chosen = resolve_view(project, view)
    rows = bom_rows(db, project, root, on, viewer=user, view=chosen)
    sums = rollup.apply(rows, project.model.semantics.bom_rollup_fields)
    header, table = export_layout(rows, project)
    escape = escape_formula if fmt == "csv" else escape_cell  # only an Excel cell has a length limit
    data = [[escape(v) if v is not None else "" for v in row] for row in table]
    # the marking of the structure: every project whose items are lines of the file (a line of another project is in
    # it with its key, title and fields) is stamped from its own model and items; a line the reader cannot read is not
    # in the file
    refs = [(project.key, root.key)]
    refs += [(r.get("project"), r["key"]) for r in rows if r.get("key") and not r.get("redacted")]
    stamp, shares = marking.of_projects(db, project, marking.by_refs(db, project, refs), locale=locale)
    held = sum(s.count for s in shares)
    own_file = chosen.key != project.model.bom_views()[0].key  # a view other than the default has its own file name
    suffix = f"-{chosen.key}" if own_file else ""
    name = f"{root.key}-BOM{suffix}{'-' + on.isoformat() if on else ''}"  # the parsed date, never the raw query text
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        w.writerows(data)
        return marking.deliver(db, project, user, ("﻿" + buf.getvalue()).encode("utf-8"), f"{name}.csv",
                               "text/csv", kind="bom", stamp=stamp, count=held, shares=shares)
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "BOM"
    ws.append(header)
    for row in data:
        ws.append(row)
    ws.freeze_panes = "A2"
    if sums:  # the structure's own totals: the first sheet stays a table the import reads back
        sheet = wb.create_sheet("Totals")
        sheet.append(["Field", "Key", "Total", "Lines without a value", "Hidden lines"])
        for row in totals_table(project, sums):
            sheet.append([escape_cell(v) if v is not None else "" for v in row])
    marking.stamp_workbook(wb, stamp)
    out = io.BytesIO()
    wb.save(out)
    return marking.deliver(db, project, user, out.getvalue(), f"{name}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", kind="bom",
                           stamp=stamp, count=held, shares=shares)


@router.get("/items/{item_key}/where-used", summary="Every structure an item is used in (paths up to the roots)")
def where_used(project_key: str, item_key: str, user: User = Depends(current_user), db: Session = Depends(get_db),
               view: str | None = None) -> dict[str, Any]:
    """Without ``view`` every structure counts (all views); with it only the lines of that view. A parent in a project
    whose model has no such view is not followed."""
    project = get_project(db, project_key, user)
    item = items_svc.get_item(db, project, item_key)
    if view:
        resolve_view(project, view)
    cache: dict[uuid.UUID, Item] = {}
    projects: dict[uuid.UUID, Project] = {}

    def get(iid: uuid.UUID) -> Item | None:
        if iid not in cache:
            cache[iid] = db.get(Item, iid)
        return cache[iid]

    def structural_of(pid: uuid.UUID) -> list[str]:
        if pid not in projects:
            projects[pid] = db.get(Project, pid)
        model = projects[pid].model
        if not view:
            return model.structural_link_types()
        found = model.bom_view(view)
        return list(found.links) if found else []

    paths: list[list[dict[str, Any]]] = []

    def up(child: Item, trail: list[dict[str, Any]], seen: frozenset, depth: int) -> None:
        parents = db.execute(
            select(Link).where(Link.target_id == child.id, Link.deleted_at.is_(None))
        ).scalars().all()
        found = False
        for link in parents:
            parent = get(link.source_id)
            if parent is None or parent.deleted_at is not None or parent.id in seen:
                continue
            if link.type_key not in structural_of(parent.project_id):
                continue
            if project_role(db, projects[parent.project_id], user) is None:
                continue  # structures in projects the user cannot see stay hidden
            found = True
            step = {"key": parent.key, "title": parent.title, "project": projects[parent.project_id].key,
                    "version": parent.version_label, "quantity": (link.attributes or {}).get("quantity"),
                    "find_number": (link.attributes or {}).get("find_number")}
            if depth < 15:
                up(parent, [step, *trail], seen | {parent.id}, depth + 1)
        if not found and trail:
            paths.append(trail)

    up(item, [], frozenset({item.id}), 0)
    direct = sorted({p[-1]["key"] for p in paths})
    return {"item": item.key, "used_in": len(direct), "direct_parents": direct, "paths": paths}
