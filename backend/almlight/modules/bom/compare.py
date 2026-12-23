"""Structure compare and accountability check (docs/12, ADR-0047): two structures - or one structure in two views, or
the structures of two roots - are compared by what each needs *in total* of every matched item.

The quantity of an item on a side is the sum of the total quantities of its lines, rolled down the structure and
multiplied by the line quantities (the BOM's ``total_quantity``). By default only the leaves of a structure are
compared: the parts that are consumed. A matched item is

* ``matched``           the same total quantity on both sides (and no different unit),
* ``quantity_differs``  on both sides, but a different total quantity or unit,
* ``only_left`` / ``only_right``  on one side only (no counterpart),
* ``multiple``          more than one item of a side shares the match (a part number used by two items, several right
                        items linked to one left item): the sums are shown, the decision is the reader's.

Match rules: ``identity`` (the same item), ``field:<key>`` (an equal field value, e.g. a part number) and
``link:<type>`` (the right item is linked to the left one by that link type, e.g. "derived from"). A line the reader
cannot see (an item of another project) is **counted as hidden and never matched** - its fields are not read. Lines
that never need a counterpart (consumables) are dropped by a query (``exclude``)."""

from __future__ import annotations

import csv
import io
import math
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.core.errors import ValidationFailed
from almlight.modules.bom import router as bom_router
from almlight.modules.bom.views import resolve_view
from almlight.modules.identity.models import User
from almlight.modules.io.xlsx_safe import escape_cell, escape_formula
from almlight.modules.items import query as item_query
from almlight.modules.items import service as items_svc
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects import marking
from almlight.modules.projects.access import get_project, may_read, project_keys
from almlight.modules.projects.metamodel import BomViewDef
from almlight.modules.projects.models import Project

router = APIRouter(prefix="/projects/{project_key}", tags=["product structure"])

CATEGORIES = ("only_left", "only_right", "quantity_differs", "multiple", "matched")
SCOPES = ("leaves", "all")
EPS = 1e-6
MAX_LINES = bom_router.MAX_ROWS  # a side that reaches the cap of the BOM is refused: its totals would be wrong


@dataclass
class Params:
    left: str
    right: str
    left_view: str | None = None
    right_view: str | None = None
    match: str = "identity"
    exclude: str | None = None
    effective: str | None = None
    scope: str = "leaves"


def params(left: str, right: str, left_view: str | None = None, right_view: str | None = None,
           match: str = "identity", exclude: str | None = None, effective: str | None = None,
           scope: str = "leaves") -> Params:
    return Params(left, right, left_view, right_view, match, exclude, effective, scope)


@dataclass
class Side:
    project: Project
    root: Item
    view: BomViewDef
    rows: list[dict[str, Any]]
    hidden: int = 0


@dataclass
class Entry:
    """One item on one side: the sum of its lines."""

    item: Item
    project: str
    quantity: float = 0.0
    units: set[str] = field(default_factory=set)
    lines: int = 0

    def out(self, home: str) -> dict[str, Any]:
        return {"key": self.item.key if self.project == home else f"{self.project}:{self.item.key}",
                "project": self.project, "title": self.item.title, "type": self.item.type_key,
                "quantity": _num(self.quantity), "unit": "/".join(sorted(self.units)) or None, "lines": self.lines}


def _num(value: float) -> int | float | None:
    if not math.isfinite(value):
        return None
    value = round(value, 6)
    return int(value) if value.is_integer() and abs(value) < 1e15 else value


def _root(db: Session, home: Project, user: User, ref: str) -> tuple[Project, Item]:
    """``KEY`` (this project) or ``PROJ:KEY``; a project the reader cannot read is 'not found'."""
    ref = (ref or "").strip()
    if not ref:
        raise ValidationFailed("A root item is needed on both sides")
    project = home
    if ":" in ref:
        pkey, ref = (p.strip() for p in ref.split(":", 1))
        project = get_project(db, pkey, user)  # NotFound without a role: no hint that it exists
    return project, items_svc.get_item(db, project, ref)


def _side(db: Session, home: Project, user: User, ref: str, view: str | None, on: date | None) -> Side:
    project, root = _root(db, home, user, ref)
    chosen = resolve_view(project, view)
    rows = bom_router.bom_rows(db, project, root, on, viewer=user, view=chosen, keep_items=True)
    if len(rows) >= MAX_LINES:
        raise ValidationFailed(f"{root.key} has more than {MAX_LINES} lines: too large to compare",
                               {"limit": MAX_LINES})
    return Side(project, root, chosen, rows)


def _parse_match(models: list[Any], match: str) -> tuple[str, str | None]:
    kind, _, arg = (match or "identity").strip().partition(":")
    arg = arg.strip()
    if kind == "identity" and not arg:
        return kind, None
    if kind == "field" and arg:
        if not any(f.key == arg for m in models for t in m.item_types for f in t.fields):
            raise ValidationFailed(f"No item type has a field '{arg}' to match by")
        return kind, arg
    if kind == "link" and arg:
        if not any(m.link_type(arg) for m in models):
            raise ValidationFailed(f"Unknown link type '{arg}' to match by")
        return kind, arg
    if kind == "shared" and arg:
        link, _, direction = arg.partition(":")
        if direction not in ("", "out", "in"):
            raise ValidationFailed("shared:<link> takes out or in as its direction")
        if not any(m.link_type(link) for m in models):
            raise ValidationFailed(f"Unknown link type '{link}' to match by")
        return kind, f"{link}:{direction or 'out'}"
    raise ValidationFailed("match must be identity, field:<key>, link:<type> or shared:<type>[:out|in]")


def _excluded(db: Session, home: Project, user: User, ql: str | None, ids: set[uuid.UUID]) -> set[uuid.UUID]:
    """The items of ``ids`` (of this project) the exclude query selects: the lines that need no counterpart."""
    if not ql or not ql.strip() or not ids:
        return set()
    free, conditions = item_query.parse_query(home, ql)
    if free or not conditions:
        raise ValidationFailed("exclude must be a query of conditions, e.g. type:consumable or state:obsolete")
    stmt = select(Item.id).where(Item.id.in_(ids), Item.project_id == home.id, Item.deleted_at.is_(None))
    stmt = item_query.apply_conditions(stmt, item_query.Context(project=home, user_id=user.id, db=db), conditions)
    return set(db.execute(stmt).scalars())


def _entries(side: Side, scope: str) -> dict[uuid.UUID, Entry]:
    """The items of a side with their total quantity. Hidden lines are only counted."""
    out: dict[uuid.UUID, Entry] = {}
    for r in side.rows:
        if r.get("redacted"):
            side.hidden += 1
            continue
        if scope == "leaves" and r["has_children"]:
            continue
        item: Item = r["_item"]
        entry = out.setdefault(item.id, Entry(item, r["project"]))
        total = r.get("total_quantity")
        if total is None or not math.isfinite(entry.quantity + total):
            raise ValidationFailed(f"The quantity of {item.key} does not fit a number: cannot be compared")
        entry.quantity += total
        entry.lines += 1
        if r.get("unit"):
            entry.units.add(str(r["unit"]))
    return out


def _norm(value: Any) -> str | None:
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    return str(value).strip().casefold() or None


def _total(entries: list[Entry]) -> float | None:
    """The summed quantity of the items of a side of a match (None: no item, or a sum that does not fit a number)."""
    if not entries:
        return None
    total = sum(e.quantity for e in entries)
    return total if math.isfinite(total) else math.inf


def _row(category: str, match: str, left: list[Entry], right: list[Entry], home: str, note: str | None = None
         ) -> dict[str, Any]:
    lq = _total(left)
    rq = _total(right)
    lu = {u for e in left for u in e.units}
    ru = {u for e in right for u in e.units}
    return {"category": category, "match": match, "left": [e.out(home) for e in left],
            "right": [e.out(home) for e in right],
            "left_quantity": _num(lq) if lq is not None else None,
            "right_quantity": _num(rq) if rq is not None else None,
            "difference": _num(rq - lq) if lq is not None and rq is not None else None,
            "unit_differs": bool(lu and ru and lu != ru), "note": note}


def compare(db: Session, home: Project, user: User, p: Params) -> dict[str, Any]:
    return compare_with_far_ends(db, home, user, p)[0]


def compare_with_far_ends(db: Session, home: Project, user: User, p: Params
                          ) -> tuple[dict[str, Any], set[tuple[str, str]]]:
    """The comparison, and the ``(project key, item key)`` of every shared far end the match used (``shared:`` mode;
    for every row category, as data and not read back from the text of the table): the items the file names that are
    on neither side."""
    far_ends: set[tuple[str, str]] = set()
    if p.scope not in SCOPES:
        raise ValidationFailed(f"scope must be one of {', '.join(SCOPES)}")
    try:
        on = date.fromisoformat(p.effective[:10]) if p.effective else None
    except ValueError:
        raise ValidationFailed("effective must be a date (YYYY-MM-DD)") from None
    left, right = (_side(db, home, user, ref, view, on)
                   for ref, view in ((p.left, p.left_view), (p.right, p.right_view)))
    kind, arg = _parse_match([home.model, left.project.model, right.project.model], p.match)
    lent, rent = _entries(left, p.scope), _entries(right, p.scope)
    gone = _excluded(db, home, user, p.exclude, {*lent, *rent})
    for entries in (lent, rent):
        for iid in gone & set(entries):
            del entries[iid]

    homekey = home.key
    groups: dict[str, tuple[list[Entry], list[Entry]]] = {}
    labels: dict[str, str] = {}
    loose: list[dict[str, Any]] = []   # items without a key to match by
    ambiguous: set[str] = set()

    def put(key: str, label: str, entry: Entry, side: int) -> None:
        groups.setdefault(key, ([], []))[side].append(entry)
        labels.setdefault(key, label)

    if kind == "identity":
        for side, entries in ((0, lent), (1, rent)):
            for iid, e in entries.items():
                put(str(iid), e.out(homekey)["key"], e, side)
    elif kind == "field":
        for side, entries in ((0, lent), (1, rent)):
            for e in entries.values():
                value = _norm(e.item.fields.get(arg))
                if value is None:
                    note = f"no value in {arg}"
                    loose.append(_row("only_left" if side == 0 else "only_right", e.out(homekey)["key"],
                                      [e] if side == 0 else [], [e] if side == 1 else [], homekey, note))
                else:
                    put(value, str(e.item.fields.get(arg)).strip(), e, side)
    elif kind == "shared":  # shared:<type>[:out|in] - both items point to the same target through the link type
        link, direction = arg.split(":")
        near, far = (Link.source_id, Link.target_id) if direction == "out" else (Link.target_id, Link.source_id)
        found = db.execute(select(near, far).where(Link.type_key == link, Link.deleted_at.is_(None),
                                                   near.in_({*lent, *rent}))).all() if lent or rent else []
        ends = {i.id: i for i in db.execute(select(Item).where(Item.id.in_({f for _, f in found}),
                                                               Item.deleted_at.is_(None))).scalars()}
        # a target in a project the reader cannot read is not a target: matching through it would reveal that it exists
        keys = project_keys(db, {t.project_id for t in ends.values()})
        reach: dict[uuid.UUID, dict[uuid.UUID, Item]] = {}
        for src, dst in found:
            end = ends.get(dst)
            if end is not None and may_read(db, user, end.project_id, home):
                reach.setdefault(src, {})[end.id] = end
        for side, entries in ((0, lent), (1, rent)):
            for iid, e in entries.items():
                targets = sorted(reach.get(iid, {}).values(), key=lambda t: t.key)
                if not targets:
                    loose.append(_row("only_left" if side == 0 else "only_right", e.out(homekey)["key"],
                                      [e] if side == 0 else [], [e] if side == 1 else [], homekey,
                                      f"not mapped by {link}"))
                for t in targets:
                    far_ends.add((keys[t.project_id], t.key))
                    put(str(t.id), t.key if t.project_id == home.id else f"{keys[t.project_id]}:{t.key}", e, side)
                    if len(targets) > 1:
                        ambiguous.add(str(t.id))
    else:  # link:<type> - the right item is linked to the left one
        for iid, e in lent.items():
            put(str(iid), e.out(homekey)["key"], e, 0)
        pairs: dict[uuid.UUID, list[uuid.UUID]] = {}
        if lent and rent:
            for src, tgt in db.execute(
                select(Link.source_id, Link.target_id).where(
                    Link.type_key == arg, Link.deleted_at.is_(None), Link.source_id.in_(set(rent)),
                    Link.target_id.in_(set(lent)))).all():
                pairs.setdefault(src, []).append(tgt)
        for iid, e in rent.items():
            targets = sorted(set(pairs.get(iid, [])), key=str)
            if not targets:
                loose.append(_row("only_right", e.out(homekey)["key"], [], [e], homekey, f"not linked by {arg}"))
            for tgt in targets:
                put(str(tgt), labels[str(tgt)], e, 1)
                if len(targets) > 1:
                    ambiguous.add(str(tgt))

    rows = list(loose)
    for key, (lefts, rights) in groups.items():
        label = labels[key]
        if lefts and rights:
            row = _row("matched", label, lefts, rights, homekey)
            if len(lefts) > 1 or len(rights) > 1 or key in ambiguous:
                row["category"], row["note"] = "multiple", "more than one item shares this match"
            elif row["difference"] is None or abs(row["difference"]) > EPS or row["unit_differs"]:
                row["category"] = "quantity_differs"
            rows.append(row)
        elif lefts:
            rows.append(_row("only_left", label, lefts, [], homekey))
        else:
            rows.append(_row("only_right", label, [], rights, homekey))
    rows.sort(key=lambda r: (CATEGORIES.index(r["category"]), r["match"].casefold()))
    summary = {c: sum(1 for r in rows if r["category"] == c) for c in CATEGORIES}
    summary["hidden"] = left.hidden + right.hidden
    summary["excluded"] = len(gone)

    def describe(s: Side, ents: dict[uuid.UUID, Entry]) -> dict[str, Any]:
        return {"key": s.root.key, "title": s.root.title, "project": s.project.key, "view": s.view.key,
                "view_label": s.view.label, "items": len(ents), "hidden": s.hidden}

    return {"left": describe(left, lent), "right": describe(right, rent), "match": p.match, "scope": p.scope,
            "effective": on.isoformat() if on else None, "summary": summary, "partial": summary["hidden"] > 0,
            "rows": rows}, far_ends


@router.get("/structure-compare", summary="Compare two structures by the total quantity of every matched item "
            "(accountability check)")
def structure_compare(project_key: str, p: Params = Depends(params), user: User = Depends(current_user),
                      db: Session = Depends(get_db)) -> dict[str, Any]:
    return compare(db, get_project(db, project_key, user), user, p)


HEADER = ["category", "match", "left", "left_title", "left_quantity", "left_unit", "right", "right_title",
          "right_quantity", "right_unit", "difference", "note"]


def _table(result: dict[str, Any]) -> list[list[Any]]:
    def join(entries: list[dict[str, Any]], k: str) -> str | None:
        return ", ".join(str(e[k]) for e in entries if e.get(k) is not None) or None

    return [[r["category"], r["match"], join(r["left"], "key"), join(r["left"], "title"), r["left_quantity"],
             join(r["left"], "unit"), join(r["right"], "key"), join(r["right"], "title"), r["right_quantity"],
             join(r["right"], "unit"), r["difference"], r["note"]] for r in result["rows"]]


@router.get("/structure-compare.{fmt}", summary="Structure compare export (csv or xlsx)")
def structure_compare_export(project_key: str, fmt: str, p: Params = Depends(params),
                             user: User = Depends(current_user), db: Session = Depends(get_db),
                             locale: str = Depends(ui_locale)) -> Response:
    if fmt not in ("csv", "xlsx"):
        raise ValidationFailed("format must be csv or xlsx")
    home = get_project(db, project_key, user)
    result, far_ends = compare_with_far_ends(db, home, user, p)
    escape = escape_formula if fmt == "csv" else escape_cell  # only an Excel cell has a length limit
    data = [[escape(v) if v is not None else "" for v in row] for row in _table(result)]
    name = f"{result['left']['key']}-vs-{result['right']['key']}-compare"
    # the marking of what the table names: the roots may lie in other projects (``PROJ:KEY``) and so may the items on
    # either side. Each project is stamped from its own model and items and written to its own audit trail; the file's
    # stamp names every marked project, so a structure of another project does not leave unmarked
    refs = [(result[side]["project"], result[side]["key"]) for side in ("left", "right")]
    refs += [(e["project"], e["key"].split(":", 1)[-1]) for r in result["rows"] for e in (*r["left"], *r["right"])]
    refs += sorted(far_ends)  # the shared far ends the match column names: their projects are in the file too
    stamp, shares = marking.of_projects(db, home, marking.by_refs(db, home, refs), locale=locale)
    held = sum(s.count for s in shares)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(HEADER)
        w.writerows(data)
        return marking.deliver(db, home, user, ("﻿" + buf.getvalue()).encode("utf-8"), f"{name}.csv",
                               "text/csv", kind="structure-compare", stamp=stamp, count=held, shares=shares)
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Compare"
    ws.append(HEADER)
    for row in data:
        ws.append(row)
    ws.freeze_panes = "A2"
    sheet = wb.create_sheet("Summary")
    sheet.append(["Category", "Count"])
    for k, v in result["summary"].items():
        sheet.append([k, v])
    marking.stamp_workbook(wb, stamp)
    out = io.BytesIO()
    wb.save(out)
    return marking.deliver(db, home, user, out.getvalue(), f"{name}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           kind="structure-compare", stamp=stamp, count=held, shares=shares)

