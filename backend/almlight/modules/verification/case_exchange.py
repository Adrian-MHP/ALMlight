"""Test-case exchange: export and import of test cases with their steps (Excel, CSV, JSON).

The layout has one row per step. A case is the group of rows that share its ``key`` (the export repeats the key on every
row, so sorting and filtering in Excel keep the steps attached); a row without key and title belongs to the case above
it (the style other test management tools write). The parser turns that layout into *logical rows* - one per case -
that the generic table import understands (``io.tabular.import_rows``): updates run through ``items_svc.update_item``
(lifecycle, change control, suspect links, versions, audit), creates through ``create_item``. Nothing here writes an
item itself, and a frozen or change-controlled case is a row error, never bypassed.

Which item types are test cases, and which field holds the steps, comes from the project's information model
(``semantics.test_case_types`` / ``semantics.test_steps_field``): a model without the binding has no step columns.
"""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy.orm import Session

from almlight.core.db import utcnow
from almlight.core.richtext import to_markdown
from almlight.modules.identity.models import User
from almlight.modules.io import tabular, xlsx_safe
from almlight.modules.items import query as item_query
from almlight.modules.items import service as items_svc
from almlight.modules.items.fields import MAX_STEPS
from almlight.modules.items.models import Item
from almlight.modules.projects.access import Viewer
from almlight.modules.projects.marking import Stamp, stamp_workbook
from almlight.modules.projects.metamodel import FieldDef
from almlight.modules.projects.models import Project
from almlight.modules.verification import selection
from almlight.modules.verification.limits import MAX_CASES, MAX_STEP_ROWS
from almlight.modules.verification.schemas import SelectionIn

FORMAT = "ariadne-test-cases/1"
STEP_COLUMNS = ["step_no", "step_action", "step_expected"]
_BOLD = Font(bold=True)
PAGE = 1000  # cases per query page of a filtered selection

# English texts of reader errors (the German texts are in locales/de.json)
TEXTS = {
    "orphan_step": "Row {} has no key and no title and there is no test case above it",
    "inconsistent_case_rows": "{}: the rows of this test case disagree in column '{}' (row {})",
    "duplicate_step_no": "{}: step number {} is used twice",
    "invalid_step": "{}: a step must be a text or an object with 'step' and 'expected'",
    "invalid_case": "The entry is not an object",
    "too_many_steps": "{}: a test case can have at most {} steps",
}


def _msg(code: str, *args: Any) -> str:
    parts = TEXTS[code].split("{}")
    return "".join(p + (str(args[i]) if i < len(args) else "") for i, p in enumerate(parts))


# --- layout ---------------------------------------------------------------------------------------------------------


@dataclass
class Layout:
    case_types: list[str]
    steps_field: str | None
    fields: dict[str, FieldDef] = field(default_factory=dict)  # custom field columns, in model order
    links: list[str] = field(default_factory=list)  # link type columns

    @property
    def header(self) -> list[str]:
        return (tabular.BASE_COLUMNS + list(self.fields) + self.links + (STEP_COLUMNS if self.steps_field else []))


def layout(project: Project) -> Layout:
    """The columns of the exchange, from the information model (test case types, their fields, link types)."""
    model, sem = project.model, project.model.semantics
    types = [t for t in model.item_types if t.key in sem.test_case_types]
    if not types:
        raise xlsx_safe.refuse("no_test_case_type", "The information model has no test case type")
    steps_field = sem.test_steps_field if any(
        f.key == sem.test_steps_field and f.type == "steps" for t in types for f in t.fields) else None
    taken = set(tabular.BASE_COLUMNS) | set(STEP_COLUMNS)
    lay = Layout([t.key for t in types], steps_field)
    for t in types:
        for f in t.fields:
            if f.type not in ("steps", "diagram") and f.key not in taken and f.key not in lay.fields:
                lay.fields[f.key] = f
    taken |= set(lay.fields)
    for lt in model.link_types:
        if not lt.structural and lt.key not in taken and ("*" in lt.sources or set(lay.case_types) & set(lt.sources)):
            lay.links.append(lt.key)
    return lay


# --- selection ------------------------------------------------------------------------------------------------------


def _is_obsolete(project: Project, item: Item) -> bool:
    wf = project.model.workflow_for(item.type_key)
    state = wf.state(item.state) if wf and item.state else None
    return bool(state and state.category == "obsolete")


def select_cases(db: Session, project: Project, user: User, *, document: str | None = None,
                 keys: list[str] | None = None, types: list[str] | None = None, q: str | None = None,
                 ql: str | None = None, cond: str | None = None, states: list[str] | None = None,
                 include_obsolete: bool = False) -> list[Item]:
    """The test cases to export: by keys, from a document (in document order) or by a query (by key); a document or
    keys can be narrowed by the query filters. Resolved through the run-selection resolver, so every lookup is scoped
    to the project and obsolete cases are left out unless asked for."""
    case_types = project.model.semantics.test_case_types
    filtered = bool(types or q or ql or cond or states)

    def matching(stop_after: int | None = None) -> list[Item]:
        """The cases the filters select, by key, obsolete ones dropped *before* anything is counted (page by page, so
        no capped list ever stands in for the real selection); ``stop_after``: stop once that many were found."""
        text, conditions = q or None, item_query.parse_conditions(cond)
        if ql:
            more_text, more = item_query.parse_query(project, ql)
            text = " ".join(x for x in (text, more_text) if x) or None
            conditions += more
        wanted = [t for t in types if t in case_types] if types else list(case_types)
        found: list[Item] = []
        offset = 0
        while wanted:
            page, total = items_svc.query_items(db, project, items_svc.ItemQuery(
                q=text, types=wanted, states=states or None, conditions=conditions or None, sort="key",
                limit=PAGE, offset=offset, user_id=user.id), max_limit=PAGE)
            found += [i for i in page if include_obsolete or not _is_obsolete(project, i)]
            offset += PAGE
            if not page or offset >= total or (stop_after is not None and len(found) >= stop_after):
                break
        return found

    if keys or document:
        src = SelectionIn(source="keys", keys=keys) if keys else SelectionIn(source="document", document=document)
        src.include_obsolete = include_obsolete
        items = [c.item for c in selection.resolve(db, project, None, src, user).candidates if c.status == "new"]
        if keys:  # named cases follow the same rule as a document or a query: obsolete ones only when asked for
            items = [i for i in items if include_obsolete or not _is_obsolete(project, i)]
        if filtered:  # the whole filter result, never a capped part of it
            allowed = {i.id for i in matching()}
            items = [i for i in items if i.id in allowed]
    else:
        items = matching(stop_after=MAX_CASES + 1)
    if len(items) > MAX_CASES:
        raise xlsx_safe.refuse("too_large", f"More than {MAX_CASES} test cases - narrow the selection")
    return items


# --- export ---------------------------------------------------------------------------------------------------------


def _steps_of(item: Item, lay: Layout) -> list[dict[str, str]]:
    value = item.fields.get(lay.steps_field) if lay.steps_field else None
    return [s for s in (value or []) if isinstance(s, dict)]


def _check_size(items: list[Item], lay: Layout) -> None:
    if sum(max(1, len(_steps_of(i, lay))) for i in items) > MAX_STEP_ROWS:
        raise xlsx_safe.refuse("too_large", f"More than {MAX_STEP_ROWS} step rows - narrow the selection")


def _table(db: Session, project: Project, items: list[Item], lay: Layout, *, excel: bool, viewer: Viewer
           ) -> tuple[list[list[Any]], list[int]]:
    """All rows of the layout (one per step) and the indexes of the first row of each case. ``excel``: cells are cut at
    the Excel cell limit (a CSV is never cut)."""
    escape = xlsx_safe.escape_cell if excel else xlsx_safe.escape_formula
    cells = tabular.item_rows(db, project, items, {k: f.type for k, f in lay.fields.items()}, lay.links,
                              viewer=viewer)
    width = len(tabular.BASE_COLUMNS) + len(lay.fields) + len(lay.links)
    rows: list[list[Any]] = []
    firsts: list[int] = []
    for item, base in zip(items, cells, strict=True):
        steps = _steps_of(item, lay) if lay.steps_field else []
        firsts.append(len(rows))
        for n in range(max(1, len(steps)) if lay.steps_field else 1):
            row = [escape(c) for c in base] if n == 0 else [item.key] + [""] * (width - 1)
            if lay.steps_field:
                s = steps[n] if n < len(steps) else None
                row += [n + 1 if s else "", escape(s.get("step", "")) if s else "",
                        escape(s.get("expected", "")) if s else ""]
            rows.append(row)
    return rows, firsts


def export_csv(db: Session, project: Project, items: list[Item], *, viewer: Viewer) -> bytes:
    """No marking inside a CSV (a cell is data the import reads back): file name, header and audit carry it."""
    lay = layout(project)
    _check_size(items, lay)
    rows, _ = _table(db, project, items, lay, excel=False, viewer=viewer)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(lay.header)
    writer.writerows(rows)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def export_xlsx(db: Session, project: Project, items: list[Item], *, viewer: Viewer,
                marking: Stamp | None = None) -> bytes:
    lay = layout(project)
    _check_size(items, lay)
    rows, firsts = _table(db, project, items, lay, excel=True, viewer=viewer)
    wb = Workbook()
    ws = wb.active
    ws.title = "Test cases"
    ws.append(lay.header)
    for row in rows:
        ws.append([str(v) if isinstance(v, bool) else v for v in row])
    ws.freeze_panes = "A2"
    for n in firsts:  # the first row of a case in bold
        for cell in ws[n + 2]:
            cell.font = _BOLD
    if rows:
        _enum_lists(ws, lay, len(rows))
    stamp_workbook(wb, marking)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _enum_lists(ws: Any, lay: Layout, rows: int) -> None:
    """Drop-down lists for the type column and for enum fields (the options of the model)."""
    lists = {"type": lay.case_types} | {k: [o.key for o in f.options] for k, f in lay.fields.items()
                                         if f.type == "enum"}
    header = lay.header
    for name, options in lists.items():
        text = ",".join(options)
        if not options or "," in "".join(options) or len(text) > 250:
            continue
        dv = DataValidation(type="list", formula1=f'"{text}"', allow_blank=True)
        ws.add_data_validation(dv)
        letter = get_column_letter(header.index(name) + 1)
        dv.add(f"{letter}2:{letter}{rows + 1}")


def export_json(db: Session, project: Project, items: list[Item], *, viewer: Viewer,
                marking: Stamp | None = None) -> bytes:
    lay = layout(project)
    _check_size(items, lay)
    cells = tabular.item_rows(db, project, items, {k: f.type for k, f in lay.fields.items()}, lay.links, viewer=viewer)
    base = len(tabular.BASE_COLUMNS)
    cases = []
    for item, row in zip(items, cells, strict=True):
        links = {lk: [k.strip() for k in str(row[base + len(lay.fields) + i]).split(",") if k.strip()]
                 for i, lk in enumerate(lay.links)}
        case: dict[str, Any] = {
            "key": item.key, "type": item.type_key, "title": item.title, "description": to_markdown(item.description),
            "state": item.state, "version": item.version_label, "applicability": item.applicability,
            "parent": row[8] or None, "fields": {k: item.fields[k] for k in lay.fields if k in item.fields}}
        if lay.steps_field:
            case["steps"] = [{"step": s.get("step", ""), "expected": s.get("expected", "")}
                             for s in _steps_of(item, lay)]
        case["links"] = {k: v for k, v in links.items() if v}
        cases.append(case)
    model = {"format": FORMAT, "exported_at": utcnow().astimezone(UTC).isoformat(),
             "project": {"key": project.key, "name": project.name}, "cases": cases}
    if marking is not None:  # a top-level key the import of this format does not read
        model["marking"] = marking.as_dict()
    return json.dumps(model, ensure_ascii=False, indent=2).encode("utf-8")


# --- import: readers ------------------------------------------------------------------------------------------------


@dataclass
class _Group:
    key: str
    first_row: int
    rows: list[tuple[int, dict[str, str]]] = field(default_factory=list)
    error: tuple[str, str] | None = None


def _int(value: str) -> int | None:
    n = xlsx_safe.parse_decimal(value)
    return int(n) if n is not None and n == int(n) else None


def _group_rows(table: list[tuple[int, list[Any]]]) -> tuple[list[_Group], list[str]]:
    header = [xlsx_safe.clean_text(h).lower() for h in table[0][1]] if table else []
    tabular.check_columns(header)
    cols: dict[str, int] = {}
    for i, name in enumerate(header):
        if name and name not in cols:
            cols[name] = i
    if "key" not in cols and "title" not in cols:
        raise xlsx_safe.refuse("missing_column", "The file needs a column 'key' or 'title'")
    groups: list[_Group] = []
    by_key: dict[str, _Group] = {}
    current: _Group | None = None
    for n, cells in table[1:]:
        d = {name: xlsx_safe.clean_text(cells[i]) if i < len(cells) else "" for name, i in cols.items()}
        key = d.get("key", "").upper()
        if key:
            current = by_key.get(key)
            if current is None:
                current = by_key[key] = _Group(key, n)
                groups.append(current)
        elif d.get("title"):
            current = _Group("", n)
            groups.append(current)
        elif current is None:
            groups.append(_Group("", n, error=("orphan_step", _msg("orphan_step", n))))
            continue
        current.rows.append((n, d))
    return groups, list(cols)


def _logical_row(g: _Group, columns: list[str], with_steps: bool) -> dict[str, Any]:
    if g.error:
        return {"__row__": g.first_row, "__error__": g.error}
    case_columns = [c for c in columns if c not in STEP_COLUMNS]
    values: dict[str, str] = {}
    for n, d in g.rows:
        for c in case_columns:
            v = d.get(c, "")
            if not v:
                continue
            if c in values and values[c] != v:
                return {"__row__": g.first_row, "key": g.key,
                        "__error__": ("inconsistent_case_rows", _msg("inconsistent_case_rows", g.key, c, n))}
            values.setdefault(c, v)
    row: dict[str, Any] = {c: values.get(c, "") for c in case_columns} | {"__row__": g.first_row, "key": g.key}
    if not with_steps:
        return row
    step_rows = [(n, d) for n, d in g.rows if d.get("step_action") or d.get("step_expected")]
    if len(step_rows) > MAX_STEPS:  # refused before anything is compared: no quadratic work on a hostile file
        return {"__row__": g.first_row, "key": g.key,
                "__error__": ("too_many_steps", _msg("too_many_steps", g.key, MAX_STEPS))}
    numbers = [_int(d.get("step_no", "")) for _, d in step_rows]
    if step_rows and all(x is not None for x in numbers):
        dup = next((x for x, n in Counter(numbers).items() if n > 1), None)
        if dup is not None:
            return {"__row__": g.first_row, "key": g.key,
                    "__error__": ("duplicate_step_no", _msg("duplicate_step_no", g.key, dup))}
        step_rows = [sr for _, sr in sorted(zip(numbers, step_rows, strict=True), key=lambda p: p[0] or 0)]
    row["__steps__"] = [{"step": d.get("step_action", ""), "expected": d.get("step_expected", "")}
                        for _, d in step_rows]
    return row


def _read_table_logical(kind: str, content: bytes, lay: Layout, notes: dict[str, Any]
                        ) -> tuple[list[dict[str, Any]], dict[str, int], list[str]]:
    table = (xlsx_safe.sheet_rows(_first_sheet(content), max_rows=MAX_STEP_ROWS, notes=notes) if kind == "xlsx"
             else xlsx_safe.read_csv(content, max_rows=MAX_STEP_ROWS))
    groups, columns = _group_rows(table)
    if len(groups) > MAX_CASES:
        raise xlsx_safe.refuse("too_many_rows", f"At most {MAX_CASES} test cases per import")
    with_steps = bool(lay.steps_field) and any(c in columns for c in STEP_COLUMNS)
    warnings = [] if with_steps or not lay.steps_field else ["steps_column_missing"]
    rows = [_logical_row(g, columns, with_steps) for g in groups]
    stats = {"rows": len(table) - 1, "cases": len(groups),
             "step_rows": sum(1 for g in groups for _, d in g.rows if d.get("step_action") or d.get("step_expected"))}
    return rows, stats, warnings


def _first_sheet(content: bytes) -> Any:
    wb = xlsx_safe.open_workbook(content)
    return xlsx_safe.sheet_by_name(wb, "Test cases") or wb.worksheets[0]



def _json_text(value: Any, *, upper: bool = False) -> str:
    text = xlsx_safe.clean_text(value) if isinstance(value, str) else ""
    return text.upper() if upper else text


def _json_steps(steps: Any) -> list[dict[str, str]] | None:
    """The steps of a JSON case as ``[{"step", "expected"}]``; ``None`` when they are not a list of texts / objects."""
    if steps is None:
        return []
    if not isinstance(steps, list) or not all(isinstance(s, (dict, str)) for s in steps):
        return None
    return [{"step": _json_text(s.get("step")), "expected": _json_text(s.get("expected"))} if isinstance(s, dict)
            else {"step": _json_text(s), "expected": ""} for s in steps]


def _read_json_logical(content: bytes, lay: Layout) -> tuple[list[dict[str, Any]], dict[str, int], list[str]]:
    try:
        data = xlsx_safe.load_json(content.decode("utf-8-sig").replace("\x00", ""))
    except (ValueError, RecursionError):
        raise xlsx_safe.refuse("unreadable_file", "Cannot read the JSON file") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise xlsx_safe.refuse("wrong_format", "The file is not a test case export (ariadne-test-cases/1)")
    cases = data.get("cases")
    if not isinstance(cases, list):
        raise xlsx_safe.refuse("missing_column", "The file has no list 'cases'")
    if len(cases) > MAX_CASES:
        raise xlsx_safe.refuse("too_many_rows", f"At most {MAX_CASES} test cases per import")
    rows: list[dict[str, Any]] = []
    step_rows = 0
    for n, case in enumerate(cases, 1):
        if not isinstance(case, dict):
            rows.append({"__row__": n, "__error__": ("invalid_case", _msg("invalid_case"))})
            continue
        row: dict[str, Any] = {"__row__": n, "key": _json_text(case.get("key"), upper=True),
                               "type": _json_text(case.get("type")), "title": _json_text(case.get("title")),
                               "parent": _json_text(case.get("parent"), upper=True)}
        for name in ("description", "applicability"):
            if name in case:  # explicit null clears, absent leaves it as it is
                row[name] = _json_text(case[name])
        if isinstance(case.get("fields"), dict):
            row["__fields__"] = case["fields"]
        if isinstance(case.get("links"), dict):
            row["__links__"] = {k: v for k, v in case["links"].items() if isinstance(v, list)}
        if lay.steps_field and "steps" in case:
            steps = _json_steps(case["steps"])
            if steps is None:
                rows.append({"__row__": n, "key": row["key"], "__error__": ("invalid_step",
                                                                              _msg("invalid_step", row["key"]))})
                continue
            row["__steps__"] = steps
            step_rows += len(steps)
        rows.append(row)
    return rows, {"rows": len(cases), "cases": len(cases), "step_rows": step_rows}, []


# --- import ---------------------------------------------------------------------------------------------------------


def import_cases(db: Session, project: Project, actor: User, filename: str, content: bytes, *,
                 default_type: str | None = None, default_parent: str | None = None, dry_run: bool = True,
                 ) -> dict[str, Any]:
    """Create and update test cases (and their steps) from an exchange file; all or nothing, ``dry_run`` writes
    nothing."""
    lay = layout(project)
    kind = xlsx_safe.detect_format(filename, content)
    notes: dict[str, Any] = {}
    rows, stats, warnings = (_read_json_logical(content, lay) if kind == "json"
                             else _read_table_logical(kind, content, lay, notes))
    if default_type is None and len(lay.case_types) == 1:
        default_type = lay.case_types[0]
    result = tabular.import_rows(db, project, actor, rows, default_type=default_type, default_parent=default_parent,
                                 allowed_types=lay.case_types, steps_field=lay.steps_field, dry_run=dry_run,
                                 change_note="Test case import")
    summary = {"created": 0, "updated": 0, "unchanged": 0, "error": 0, "links": 0} | result["summary"]
    out = {"dry_run": dry_run, "applied": result["applied"], "format": kind, **stats, "summary": summary,
           "warnings": sorted(set(warnings) | set(result.get("warnings", []))), "results": result["results"]}
    return xlsx_safe.add_notes(out, notes)
