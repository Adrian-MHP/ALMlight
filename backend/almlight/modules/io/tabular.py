"""CSV / Excel export and import of items.

Columns: ``key, type, title, state, version, owner, description, applicability, parent`` plus one
column per custom field (header = field key) and one per outgoing link type (header = link type
key, cell = comma-separated target keys). Import accepts the same layout: rows with an existing
``key`` update that item, rows without create one. Everything runs in a single transaction, and
``dry_run`` validates and reports without writing.

Rich text travels as Markdown (formatting, lists, tables, links and images survive editing in Excel); a cell
that was not changed leaves the item text exactly as it is. Text that starts with ``= + - @`` is escaped on export
and unescaped on import (``xlsx_safe``), so a spreadsheet never evaluates it and a round trip returns it unchanged.

Test steps are written as numbered lines (``1. action → expected``) and are *not* read back by this layout (one
row = one item): a ``steps`` cell is ignored with the warning ``steps_ignored``. The test-case exchange
(``verification/case_exchange.py``) reads steps; it feeds this module's ``import_rows`` with logical rows.
"""

from __future__ import annotations

import csv
import io
from typing import Any

from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.errors import DomainError, ValidationFailed
from almlight.core.richtext import text_key, to_markdown, to_text
from almlight.modules.identity.models import User
from almlight.modules.io import xlsx_safe
from almlight.modules.items import service as items_svc
from almlight.modules.items.fields import keyvalue_text
from almlight.modules.items.models import Item
from almlight.modules.links import service as links_svc
from almlight.modules.links.models import Link
from almlight.modules.projects.access import Viewer, has_role, may_read, project_keys
from almlight.modules.projects.models import Project

BASE_COLUMNS = ["key", "type", "title", "state", "version", "owner", "description", "applicability", "parent"]
MAX_ROWS = 20_000


class RowError(ValidationFailed):
    """A row that cannot be applied, with a machine readable code (``locked``, ``not_a_test_case`` ...)."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message, details)
        self.code = code


def steps_text(steps: list[Any]) -> str:
    """Test steps as numbered lines, the form Word and PDF use: ``1. action → expected``."""
    return "\n".join(
        f"{i}. {s.get('step', '')} → {s.get('expected', '')}".rstrip(" →") if isinstance(s, dict) else f"{i}. {s}"
        for i, s in enumerate(steps, 1))


def _rows_for_export(db: Session, project: Project, types: list[str] | None, query: Any = None, *,
                     excel: bool = False, viewer: Viewer) -> tuple[list[str], list[list[Any]]]:
    model = project.model
    if query is not None:  # the item list's filter (search, states, traceability gap, release)
        from almlight.modules.items.service import query_items

        items = query_items(db, project, query, max_limit=MAX_ROWS)[0]
        present = {i.type_key for i in items}
        selected = [t for t in model.item_types if t.key in present]
    else:
        selected = [t for t in model.item_types if not types or t.key in types]
        stmt = select(Item).where(Item.project_id == project.id, Item.deleted_at.is_(None),
                                  Item.type_key.in_([t.key for t in selected])).order_by(Item.type_key, Item.seq)
        items = db.execute(stmt).scalars().all()
    fields: dict[str, str] = {}  # column -> field type
    for t in selected:
        for f in t.fields:
            # a diagram canvas is no cell value (and openpyxl cannot write a dict at all)
            if f.type != "diagram":
                fields.setdefault(f.key, f.type)
    link_keys = [lt.key for lt in model.link_types if not lt.structural]
    header = BASE_COLUMNS + list(fields) + link_keys
    rows = item_rows(db, project, items, fields, link_keys, viewer=viewer)
    escape = xlsx_safe.escape_cell if excel else xlsx_safe.escape_formula  # only an Excel cell has a length limit
    return header, [[escape(c) for c in row] for row in rows]


def item_rows(db: Session, project: Project, items: list[Item], fields: dict[str, str], link_keys: list[str],
              *, viewer: Viewer) -> list[list[Any]]:
    """One row per item: the base columns, one cell per field (``fields``: key -> field type) and one per link type.
    Values are as stored (not escaped). A link to an item in a project ``viewer`` cannot read is left out of its cell:
    a cell holds keys only and has no room for a marker (docs/04)."""
    structural = project.model.structural_link_types()
    ids = [i.id for i in items]
    outgoing: dict[Any, dict[str, list[str]]] = {i: {} for i in ids}
    parents: dict[Any, str] = {}
    users = {u.id: u.username for u in db.execute(select(User)).scalars()}
    if ids:
        for link, target_key, target_project in db.execute(
            select(Link, Item.key, Item.project_id).join(Item, Item.id == Link.target_id)
            .where(Link.source_id.in_(ids), Link.deleted_at.is_(None))
        ).all():
            if not may_read(db, viewer, target_project, project):
                continue
            # a target in another project is written PROJ:KEY, as in POST /links, so that importing it again finds it
            home = target_project == project.id
            ref = target_key if home else f"{project_keys(db, [target_project])[target_project]}:{target_key}"
            outgoing[link.source_id].setdefault(link.type_key, []).append(ref)
        for link, source_key in db.execute(
            select(Link, Item.key).join(Item, Item.id == Link.source_id)
            .where(Link.target_id.in_(ids), Link.type_key.in_(structural), Link.deleted_at.is_(None),
                   Item.project_id == project.id, Item.deleted_at.is_(None))
        ).all():
            parents.setdefault(link.target_id, source_key)
    out = []
    for it in items:
        row = [it.key, it.type_key, it.title, it.state or "", it.version_label, users.get(it.owner_id, ""),
               to_markdown(it.description), it.applicability or "", parents.get(it.id, "")]
        for fk, ftype in fields.items():
            v = it.fields.get(fk)
            if ftype == "keyvalue" and isinstance(v, list):  # parameters as "key=value; key=value"
                v = keyvalue_text(v)
            elif ftype == "steps" and isinstance(v, list):  # test steps as numbered lines (see module text)
                v = steps_text(v)
            elif isinstance(v, list):  # tags and multi-select
                v = ", ".join(str(e) for e in v)
            elif isinstance(v, dict):
                v = ""
            row.append("" if v is None else v)
        for lk in link_keys:
            row.append(", ".join(sorted(outgoing[it.id].get(lk, []))))
        out.append(row)
    return out


def export_csv(db: Session, project: Project, types: list[str] | None = None, query: Any = None,
               *, viewer: Viewer) -> bytes:
    header, rows = _rows_for_export(db, project, types, query, viewer=viewer)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM so Excel detects UTF-8


def export_xlsx(db: Session, project: Project, types: list[str] | None = None, query: Any = None,
                *, viewer: Viewer) -> bytes:
    header, rows = _rows_for_export(db, project, types, query, excel=True, viewer=viewer)
    wb = Workbook()
    ws = wb.active
    ws.title = "Items"
    ws.append(header)
    for row in rows:
        ws.append([str(v) if isinstance(v, bool) else v for v in row])
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def cell_text(value: Any) -> str:
    """A cell of a table file as text (whole numbers without a decimal point)."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def read_table(filename: str, content: bytes, *, max_rows: int = MAX_ROWS, notes: dict[str, Any] | None = None
               ) -> list[tuple[int, list[str]]]:
    """The records of an `.xlsx` (first sheet) or CSV file as `(file row, cells)`; the header is row 1. `notes`
    collects what the reader wants to tell (`xlsx_safe.GAP_WARNING`)."""
    if filename.lower().endswith(xlsx_safe.SPREADSHEET_EXT):
        wb = xlsx_safe.open_workbook(content)
        rows = xlsx_safe.sheet_rows(wb.worksheets[0], max_rows=max_rows, notes=notes)
    else:
        rows = xlsx_safe.read_csv(content, max_rows=max_rows)
    return [(n, [cell_text(v) for v in cells]) for n, cells in rows]


def check_columns(header: list[str]) -> None:
    """Names starting with ``__`` are the importer's own keys for a logical row (``__fields__``, ``__error__`` ...):
    a file must not use them as a column."""
    reserved = [h for h in header if h.startswith("__")]
    if reserved:
        raise xlsx_safe.refuse("reserved_column", "A column name must not start with '__'", columns=reserved[:5])


def _read_table(filename: str, content: bytes, notes: dict[str, Any] | None = None
                ) -> list[tuple[int, dict[str, str]]]:
    rows = read_table(filename, content, notes=notes)
    if not rows:
        return []
    header = [h.strip() for h in rows[0][1]]
    check_columns(header)
    return [(n, {header[i]: v for i, v in enumerate(cells) if i < len(header)}) for n, cells in rows[1:]]


def import_table(
    db: Session, project: Project, actor: User, filename: str, content: bytes, *, default_type: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    notes: dict[str, Any] = {}
    table = _read_table(filename, content, notes)
    rows = [{**{(k or "").strip().lower(): (v or "").strip() for k, v in raw.items() if k}, "__row__": n}
            for n, raw in table]
    return xlsx_safe.add_notes(import_rows(db, project, actor, rows, default_type=default_type, dry_run=dry_run),
                               notes)


def _check_typed(f: Any, key: str, value: Any) -> None:
    """A typed value from a JSON file: only what the field type can take (a list for a multi-select, tags or key/value
    list, an object for key/value), so that validation later sees nothing it cannot compare."""
    if f is None:
        raise ValidationFailed(f"unknown field '{key}'")
    if isinstance(value, dict):
        ok = f.type == "keyvalue"
    elif isinstance(value, list):
        ok = f.type == "keyvalue" or (f.type in ("multienum", "tags") and all(isinstance(v, str) for v in value))
    else:
        ok = value is None or isinstance(value, (str, int, float, bool))
    if not ok:
        raise ValidationFailed(f"'{key}' has a value that its field type cannot take")


def import_rows(
    db: Session, project: Project, actor: User, rows: list[dict[str, Any]], *, default_type: str | None = None,
    default_parent: str | None = None, allowed_types: list[str] | None = None, steps_field: str | None = None,
    dry_run: bool = True, change_note: str = "CSV/Excel import",
) -> dict[str, Any]:
    """Create or update items from logical rows, all or nothing in one savepoint (``dry_run`` rolls it back).

    A logical row is a dict of lower-case column name -> stripped text (a column that is absent is not touched) plus
    optional extras: ``__row__`` (the number reported for the row), ``__error__`` (``(code, text)``: the row was refused
    by the reader and is reported as it is), ``__fields__`` (typed field values, ``None`` clears), ``__steps__`` (the
    value of the ``steps_field``) and ``__links__`` (link type -> target keys). ``allowed_types`` limits the item types
    (the test-case exchange: test cases only); ``default_parent`` places *created* items under that item.
    """
    model = project.model
    link_keys = {lt.key for lt in model.link_types if not lt.structural}
    results: list[dict[str, Any]] = []
    warnings: set[str] = set()
    errors = 0
    created: dict[str, Item] = {}
    pending_links: list[tuple[int, Item, str, list[str]]] = []
    pending_parents: list[tuple[int, Item, str]] = []
    by_row: dict[int, dict[str, Any]] = {}
    links_created = 0

    def linked(idx: int) -> None:
        """A row whose only change is a new link still counts as updated."""
        nonlocal links_created
        links_created += 1
        r = by_row.get(idx)
        if r is not None and r["action"] == "unchanged":
            r["action"] = "updated"

    def fail(idx: int, exc: DomainError, key: str | None = None) -> None:
        nonlocal errors
        errors += 1
        entry: dict[str, Any] = {"row": idx, "action": "error", "error": exc.message, "details": exc.details,
                                 "code": exc.code}
        if key:
            entry["key"] = key
        results.append(entry)

    savepoint = db.begin_nested()
    try:
        for position, row in enumerate(rows, start=2):  # row 1 is the header
            idx = row.get("__row__", position)
            if "__error__" in row:
                code, text = row["__error__"]
                fail(idx, RowError(code, text), row.get("key") or None)
                continue
            key = row.get("key", "").upper()
            try:
                cut = next((k for k, v in row.items() if not k.startswith("__") and xlsx_safe.is_cut(v)), None) \
                    or ("steps" if any(xlsx_safe.is_cut(v) for s in row.get("__steps__") or [] for v in s.values())
                        else None)
                if cut:  # a text the export had to cut: importing it would silently shorten the item
                    raise RowError("truncated_cell", f"The text in '{cut}' was cut when the file was exported "
                                   "- importing it would shorten the item")
                type_key = row.get("type") or default_type
                existing = None
                if key:
                    existing = db.execute(
                        select(Item).where(Item.project_id == project.id, Item.key == key, Item.deleted_at.is_(None))
                    ).scalar_one_or_none()
                if existing is None and not type_key:
                    raise ValidationFailed("column 'type' is required for new items")
                t = items_svc.item_type(project, existing.type_key if existing else type_key)
                if allowed_types is not None and t.key not in allowed_types:
                    raise RowError("not_a_test_case", f"{existing.key} is not a test case" if existing
                                   else f"type '{t.key}' is not a test case type")
                field_values: dict[str, Any] = {}
                for f in t.fields:
                    if f.type == "diagram" or f.computed:
                        continue
                    if f.type == "steps":
                        if f.key == steps_field and row.get("__steps__") is not None:
                            field_values[f.key] = row["__steps__"]
                        elif row.get(f.key):
                            warnings.add("steps_ignored")
                        continue
                    if f.key in row and row[f.key] != "":
                        val: Any = row[f.key]
                        if f.type in ("multienum", "tags"):
                            val = [v.strip() for v in val.split(",") if v.strip()]
                        field_values[f.key] = val
                defs = {f.key: f for f in t.fields}
                for fk, fv in (row.get("__fields__") or {}).items():
                    _check_typed(defs.get(fk), fk, fv)
                    field_values[fk] = fv
                steps_before = len((existing.fields.get(steps_field) or []) if existing and steps_field else [])
                if existing:
                    desc = row.get("description")
                    if desc is not None and text_key(desc) in (text_key(to_markdown(existing.description)),
                                                               text_key(to_text(existing.description))):
                        desc = None  # untouched cell: keep the rich text exactly as it is
                    change = items_svc.ContentChange(
                        title=row.get("title") or None,
                        description=desc,
                        fields=field_values or None,
                        applicability=row.get("applicability", items_svc._UNSET),
                    )
                    before = existing.version_no
                    items_svc.update_item(db, project, actor, existing, change, change_note=change_note)
                    item = existing
                    action = "updated" if existing.version_no != before else "unchanged"
                else:
                    item = items_svc.create_item(
                        db, project, actor, type_key=t.key, title=row.get("title", ""),
                        description=row.get("description", ""), fields=field_values,
                        applicability=row.get("applicability") or None, kind="import",
                        change_note=change_note,
                    )
                    action = "created"
                    if key:
                        created[key] = item
                parent_ref = row.get("parent") or (default_parent if action == "created" else None)
                if parent_ref:
                    pending_parents.append((idx, item, parent_ref.upper()))
                for lk in link_keys:
                    if row.get(lk):
                        pending_links.append((idx, item, lk, [k.strip().upper() for k in row[lk].split(",") if k]))
                for lk, targets in (row.get("__links__") or {}).items():
                    if lk not in link_keys:
                        raise ValidationFailed(f"unknown link type '{lk}'")
                    if targets:
                        pending_links.append((idx, item, lk, [str(k).strip().upper() for k in targets if k]))
                results.append({"row": idx, "action": action, "key": item.key})
                if steps_field and row.get("__steps__") is not None:
                    results[-1]["steps"] = {"from": steps_before, "to": len(item.fields.get(steps_field) or [])}
                by_row[idx] = results[-1]
            except DomainError as exc:
                fail(idx, exc, key or None)

        def resolve(ref: str) -> Item | None:
            if ref in created:
                return created[ref]
            return db.execute(
                select(Item).where(Item.project_id == project.id, Item.key == ref, Item.deleted_at.is_(None))
            ).scalar_one_or_none()

        def resolve_target(ref: str) -> Item | None:
            """A link target: a key of this project, or PROJ:KEY — in a project the importing user can read, the same
            rule as POST /links (a key never silently means the item of this project with the same number)."""
            if ":" not in ref:
                return resolve(ref)
            other_key, item_key = ref.split(":", 1)
            other = db.execute(select(Project).where(Project.key == other_key.strip().upper())).scalar_one_or_none()
            if other is None or not has_role(db, other, actor, "viewer"):
                return None  # "not found": whether the project exists is not revealed
            return db.execute(select(Item).where(Item.project_id == other.id, Item.key == item_key.strip().upper(),
                                                 Item.deleted_at.is_(None))).scalar_one_or_none()

        for idx, item, parent_key in pending_parents:
            parent = resolve(parent_key)
            try:
                if parent is None:
                    raise ValidationFailed(f"parent '{parent_key}' not found")
                structural = items_svc._structural_type_for(project, parent.type_key, item.type_key)
                already = db.execute(select(Link.id).where(Link.source_id == parent.id, Link.target_id == item.id,
                                                           Link.type_key == structural,
                                                           Link.deleted_at.is_(None))).scalar()
                if not already:
                    links_svc.create_link(db, project, actor, type_key=structural, source=parent, target=item)
                    linked(idx)
            except DomainError as exc:
                fail(idx, exc, item.key)
        for idx, item, lk, targets in pending_links:
            for ref in targets:
                target = resolve_target(ref)
                try:
                    if target is None:
                        raise ValidationFailed(f"{lk} target '{ref}' not found")
                    already = db.execute(select(Link.id).where(Link.source_id == item.id, Link.target_id == target.id,
                                                               Link.type_key == lk,
                                                               Link.deleted_at.is_(None))).scalar()
                    if not already:
                        links_svc.create_link(db, project, actor, type_key=lk, source=item, target=target)
                        linked(idx)
                except DomainError as exc:
                    fail(idx, exc, item.key)
        if dry_run or errors:
            savepoint.rollback()
        else:
            savepoint.commit()
    except Exception:
        savepoint.rollback()
        raise
    summary: dict[str, int] = {}
    for r in results:
        summary[r["action"]] = summary.get(r["action"], 0) + 1
    if links_created:
        summary["links"] = links_created
    out = {"dry_run": dry_run, "applied": not dry_run and errors == 0, "rows": len(rows), "summary": summary,
           "results": results}
    if warnings:
        out["warnings"] = sorted(warnings)
    return out
