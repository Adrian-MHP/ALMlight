"""Report CRUD and widget evaluation.

A widget is evaluated independently; an error in one widget (e.g. a type that does not exist in this project's
information model) is returned as that widget's error and does not break the report.
"""

from __future__ import annotations

import io
import json
import math
import uuid
from collections import defaultdict
from datetime import timedelta
from typing import Any

from openpyxl import Workbook
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import Numeric, Select, case, func, select
from sqlalchemy.orm import Session

from almlight.core.db import utcnow
from almlight.core.errors import DomainError, Forbidden, NotFound, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.identity.models import User
from almlight.modules.io.xlsx_safe import escape_cell
from almlight.modules.items import query as item_query
from almlight.modules.items import service as items_svc
from almlight.modules.items.models import DEFER_HEAVY, Item, ItemVersion
from almlight.modules.links import service as links_svc
from almlight.modules.projects.access import Viewer, has_role
from almlight.modules.projects.marking import Stamp, stamp_workbook
from almlight.modules.projects.metamodel import FieldDef
from almlight.modules.projects.models import Project
from almlight.modules.reports import kpis
from almlight.modules.reports.models import Report
from almlight.modules.reports.schemas import ItemFilter, ReportIn, Widget
from almlight.modules.reports.templates import TEMPLATES
from almlight.modules.variants import expressions
from almlight.modules.variants import service as variants_svc
from almlight.modules.verification import service as verification
from almlight.modules.workflow.models import WorkflowEvent

MAX_ITEMS = 50_000


# --- CRUD --------------------------------------------------------------------------------------


def visible_reports(db: Session, project: Project, user: User) -> list[Report]:
    rows = db.execute(select(Report).where(Report.project_id == project.id).order_by(Report.title)).scalars().all()
    return [r for r in rows if r.visibility == "project" or r.owner_id == user.id]


def get_report(db: Session, project: Project, user: User, report_id: uuid.UUID) -> Report:
    r = db.get(Report, report_id)
    if r is None or r.project_id != project.id or (r.visibility == "private" and r.owner_id != user.id):
        raise NotFound("Report not found")
    return r


def value_field_of(project: Project, w: Widget) -> FieldDef:
    """The number field a ``sum`` / ``avg`` widget aggregates: a custom number or integer field of the model."""
    name = (w.value_field or "").strip()
    if not name:
        raise ValidationFailed(f"The {w.metric} metric needs a value_field (a number field)")
    key = name[6:] if name.startswith("field.") else name
    fdef = item_query.custom_fields(project).get(key)
    if fdef is None:
        raise ValidationFailed(f"Unknown value field '{name}'", {"value_field": name})
    if fdef.type not in ("integer", "number"):
        raise ValidationFailed(f"'{name}' is a {fdef.type} field; {w.metric} needs a number or integer field",
                               {"value_field": name})
    return fdef


def check_widget(project: Project, w: Widget) -> None:
    """Refuse a widget the model cannot answer: a query-language filter that does not parse (unknown field or link
    type, nesting too deep) and a sum / average over anything but a number field."""
    for f in (w.filter, w.percent_of):
        if f is not None and f.ql and f.ql.strip():
            item_query.parse_query(project, f.ql)
    if w.type == "kpi" and w.metric in ("sum", "avg"):
        value_field_of(project, w)
    if w.type == "kpi" and w.metric == "percent" and w.percent_of is not None:
        # the numerator joins both filters as "(a) (b)": that text has limits of its own (length, nesting) which each
        # part may pass alone, and a KPI whose combined filter breaks them would fail at every evaluation
        combined = _both(w.filter.ql, w.percent_of.ql)
        if combined and len(combined) > item_query.MAX_QUERY_LENGTH:
            raise ValidationFailed(f"The filter and the numerator of this KPI together make a query longer than "
                                   f"{item_query.MAX_QUERY_LENGTH} characters")
        if combined and combined.strip():
            item_query.parse_query(project, combined)


def _check_widgets(project: Project, widgets: list[Widget]) -> list[dict[str, Any]]:
    ids = [w.id for w in widgets]
    if len(ids) != len(set(ids)):
        raise ValidationFailed("Widget ids must be unique")
    for w in widgets:
        check_widget(project, w)
    return [w.model_dump(mode="json") for w in widgets]


def create_report(db: Session, project: Project, actor: User, body: ReportIn) -> Report:
    widgets = body.widgets
    if body.template:
        tpl = TEMPLATES.get(body.template)
        if tpl is None:
            raise ValidationFailed(f"Unknown report template '{body.template}'", {"available": sorted(TEMPLATES)})
        widgets = widgets or [Widget.model_validate(w) for w in tpl["widgets"]]
    report = Report(project_id=project.id, title=body.title.strip(), description=body.description,
                    visibility=body.visibility, widgets=_check_widgets(project, widgets), template_key=body.template,
                    owner_id=actor.id)
    db.add(report)
    db.flush()
    audit.record(db, actor=actor, action="report.created", entity_type="report", entity_id=report.id,
                 project_id=project.id, summary=f"Created report '{report.title}'")
    return report


def _ensure_can_edit(db: Session, project: Project, actor: User, report: Report) -> None:
    if report.owner_id != actor.id and not has_role(db, project, actor, "manager"):
        raise Forbidden("Only the owner or a project manager can change this report")


def update_report(db: Session, project: Project, actor: User, report: Report, body: ReportIn) -> Report:
    _ensure_can_edit(db, project, actor, report)
    report.title = body.title.strip()
    report.description = body.description
    report.visibility = body.visibility
    report.widgets = _check_widgets(project, body.widgets)
    report.updated_at = utcnow()
    audit.record(db, actor=actor, action="report.updated", entity_type="report", entity_id=report.id,
                 project_id=project.id, summary=f"Updated report '{report.title}'")
    return report


def delete_report(db: Session, project: Project, actor: User, report: Report) -> None:
    _ensure_can_edit(db, project, actor, report)
    db.delete(report)
    audit.record(db, actor=actor, action="report.deleted", entity_type="report", entity_id=report.id,
                 project_id=project.id, summary=f"Deleted report '{report.title}'")


# --- item selection ------------------------------------------------------------------------------


# What a widget never reads of an item (see DEFER_HEAVY).
_HEAVY = DEFER_HEAVY


def _statement(project: Project, f: ItemFilter, db: Session | None = None,
               user_id: uuid.UUID | None = None) -> Select:
    """The items a filter selects — through the same engine and project scope as the item list. ``ql`` is the query
    language of the item list (its words join ``q``; conditions, also on linked items, apply as in the list)."""
    for t in f.types:
        items_svc.item_type(project, t)
    q, conditions = f.q, None
    if f.ql and f.ql.strip():
        text, parsed = item_query.parse_query(project, f.ql)
        q = " ".join(x for x in (f.q, text) if x) or None
        conditions = parsed or None
    return items_svc._filtered(project, items_svc.ItemQuery(
        q=q, types=f.types or None, states=f.states or None, owner_id=f.owner, suspect=f.suspect,
        field_filters=f.fields or None, conditions=conditions, user_id=user_id), db)


def select_items(db: Session, project: Project, f: ItemFilter, user_id: uuid.UUID | None = None) -> list[Item]:
    stmt = _statement(project, f, db, user_id)
    items = list(db.execute(stmt.options(*_HEAVY).order_by(Item.type_key, Item.seq).limit(MAX_ITEMS)).scalars())
    if f.variant:
        variant = items_svc.get_item(db, project, f.variant)
        selection = variants_svc.selection_of(variant)
        items = [i for i in items if _applies(i.applicability, selection)]
    return items


def count_items(db: Session, project: Project, f: ItemFilter, user_id: uuid.UUID | None = None) -> int:
    """How many items the filter selects, counted in the database. A variant filter evaluates each item's
    applicability expression, which only Python can, so it counts the loaded items."""
    if f.variant:
        return len(select_items(db, project, f, user_id))
    stmt = _statement(project, f, db, user_id)
    return db.execute(stmt.with_only_columns(func.count(Item.id)).order_by(None)).scalar_one()


def _aggregate(db: Session, project: Project, w: Widget, user_id: uuid.UUID | None) -> dict[str, Any]:
    """KPI ``sum`` / ``avg`` of a number field over the selected items, in the database. An item without a value
    (or with a non-number) is not a zero: it is left out of the sum and the average and reported as ``missing``."""
    fdef = value_field_of(project, w)
    base = {"metric": w.metric, "value_field": fdef.key, "field_label": fdef.label, "unit": ""}
    if w.filter.variant:  # applicability is evaluated per item
        selected = select_items(db, project, w.filter, user_id)
        vals = [v for it in selected for v in [it.fields.get(fdef.key)]
                if isinstance(v, (int, float)) and not isinstance(v, bool)]
        total_items, counted, total = len(selected), len(vals), sum(vals)
        try:
            avg = total / counted if counted else None
        except OverflowError:  # integers too large for a float
            avg = None
    else:
        el = Item.fields[fdef.key]
        num = case((func.jsonb_typeof(el) == "number", el.astext.cast(Numeric)), else_=None)
        stmt = _statement(project, w.filter, db, user_id).with_only_columns(
            func.count(Item.id), func.count(num), func.sum(num), func.avg(num)).order_by(None)
        total_items, counted, total, avg = db.execute(stmt).one()
        total = total if total is not None else 0
    raw = total if w.metric == "sum" else avg
    value = _plain_number(raw)
    status = None
    if w.target is not None and value is not None:
        status = "good" if value >= w.target else "bad"
    out = {**base, "value": value, "count": total_items, "counted": counted, "missing": total_items - counted,
           "target": w.target, "status": status}
    if value is None and (raw is not None or (counted and w.metric == "avg")):
        out["note"] = NOT_REPRESENTABLE
    return out


NOT_REPRESENTABLE = "The result is too large to be shown as a number"


def _plain_number(v: Any) -> int | float | None:
    """A sum or average as a JSON number; None when it is not one (too large for a float, infinite, not a number)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(f):  # JSON cannot carry it: the whole report would answer 500
        return None
    return int(f) if f.is_integer() else round(f, 6)


def _applies(expr: str | None, selection: set[str]) -> bool:
    try:
        return expressions.applies(expr, selection)
    except Exception:  # noqa: BLE001
        return False


def _both(a: str | None, b: str | None) -> str | None:
    """Two query-language filters as one (both must hold)."""
    return f"({a}) ({b})" if a and b else (b or a)


def _merge(a: ItemFilter, b: ItemFilter) -> ItemFilter:
    return ItemFilter(
        types=b.types or a.types, states=b.states or a.states, q=b.q or a.q,
        ql=_both(a.ql, b.ql), fields={**a.fields, **b.fields},
        owner=b.owner or a.owner, suspect=b.suspect if b.suspect is not None else a.suspect,
        variant=b.variant or a.variant,
    )


class _Labels:
    def __init__(self, db: Session, project: Project):
        self.db, self.model = db, project.model
        self._users: dict[uuid.UUID, str] | None = None

    def group_value(self, item: Item, dim: str) -> tuple[str, str]:
        """(key, label) of an item along a dimension: state | type | owner | category | field:<key>."""
        check_dimension(dim)
        if dim == "state":
            value: Any = item.state
        elif dim == "owner":
            value = item.owner_id
        elif dim.startswith("field:"):
            value = item.fields.get(dim[6:])
        else:
            value = None
        return self.label(dim, item.type_key, value)

    def label(self, dim: str, type_key: str, value: Any) -> tuple[str, str]:
        """(key, label) of a value along a dimension, for an item of ``type_key`` — the one place both the
        item-by-item and the database-grouped evaluation take their keys and labels from."""
        if dim == "state":
            wf = self.model.workflow_for(type_key)
            st = wf.state(value) if wf else None
            return (value or "-", st.label if st else (value or "no lifecycle"))
        if dim == "type":
            t = self.model.item_type(type_key)
            return (type_key, t.label if t else type_key)
        if dim == "category":
            t = self.model.item_type(type_key)
            return (t.category if t else "other", (t.category if t else "other").capitalize())
        if dim == "owner":
            if self._users is None:
                self._users = {u.id: u.display_name for u in self.db.execute(select(User)).scalars()}
            return (str(value), self._users.get(value, "unassigned"))
        key = dim[6:]
        v = value
        if v in (None, "", []):
            return ("-", "not set")
        if isinstance(v, list):
            v = ", ".join(map(str, v))
        t = self.model.item_type(type_key)
        fdef = t.field(key) if t else None
        if fdef and fdef.type == "enum":
            return (str(v), next((o.label for o in fdef.options if o.key == v), str(v)))
        if isinstance(v, bool):
            return (str(v).lower(), "Yes" if v else "No")
        return (str(v), str(v))


def check_dimension(dim: str) -> None:
    if dim not in ("state", "type", "category", "owner") and not (dim.startswith("field:") and len(dim) > 6):
        raise ValidationFailed(f"Unknown grouping '{dim}' (use state, type, category, owner or field:<key>)")


def _dimension_columns(dim: str) -> list[Any]:
    """The columns a dimension groups by in the database (the item type is always grouped by besides: the labels of
    states and enum options depend on it). A field is grouped by its JSON type and text, which ``_json_value`` turns
    back into the value the item would hold."""
    if dim == "state":
        return [Item.state]
    if dim == "owner":
        return [Item.owner_id]
    if dim.startswith("field:"):
        v = Item.fields[dim[6:]]
        return [func.jsonb_typeof(v), v.astext]
    return []


def _json_value(json_type: str | None, text: str | None) -> Any:
    if json_type is None or json_type == "null" or text is None:
        return None
    if json_type == "boolean":
        return text == "true"
    if json_type == "number":
        try:
            return int(text)
        except ValueError:
            return float(text)
    if json_type in ("array", "object"):
        return json.loads(text)
    return text


def _grouped_counts(db: Session, project: Project, f: ItemFilter, dims: list[str], labels: _Labels,
                    user_id: uuid.UUID | None = None) -> list[tuple[list[tuple[str, str]], int]]:
    """Count the items per combination of the dimensions in the database: [([(key, label) per dim], count)]."""
    cols_per_dim = [_dimension_columns(d) for d in dims]
    cols = [Item.type_key, *[c for cs in cols_per_dim for c in cs]]
    stmt = _statement(project, f, db, user_id).with_only_columns(*cols, func.count(Item.id))
    stmt = stmt.group_by(*cols).order_by(None)
    out = []
    for row in db.execute(stmt).all():
        type_key, n, pos, keys = row[0], row[-1], 1, []
        for d, cs in zip(dims, cols_per_dim, strict=True):
            part = row[pos:pos + len(cs)]
            pos += len(cs)
            value = _json_value(*part) if d.startswith("field:") else (part[0] if part else None)
            keys.append(labels.label(d, type_key, value))
        out.append((keys, n))
    return out


def _stack_order(project: Project, dim: str | None, stacks: dict[str, str]) -> list[tuple[str, str]]:
    """Stack segments in a stable order (the order of an enum field's options, else by label), so that a series keeps
    its colour from one evaluation to the next."""
    if dim and dim.startswith("field:"):
        options: list[str] = []
        for t in project.model.item_types:
            fdef = t.field(dim[6:])
            if fdef and fdef.type == "enum":
                options += [o.key for o in fdef.options if o.key not in options]
        rank = {k: i for i, k in enumerate(options)}
        return sorted(stacks.items(), key=lambda kv: (rank.get(kv[0], len(rank)), kv[0] == "-", kv[1].lower()))
    return sorted(stacks.items(), key=lambda kv: (kv[0] == "-", kv[1].lower()))


_TABLE_ORDER = {
    "key": lambda: [Item.type_key, Item.seq],
    "title": lambda: [func.lower(Item.title).collate("C"), Item.type_key, Item.seq],
    "-updated": lambda: [Item.updated_at.desc(), Item.type_key, Item.seq],
    "updated": lambda: [Item.updated_at, Item.type_key, Item.seq],
    "state": lambda: [func.coalesce(Item.state, "").collate("C"), Item.seq, Item.type_key],
}


# --- evaluation ------------------------------------------------------------------------------------


def evaluate(db: Session, project: Project, w: Widget, *, viewer: Viewer) -> dict[str, Any]:
    try:
        return {"ok": True, **_evaluate(db, project, w, viewer=viewer)}
    except DomainError as exc:
        return {"ok": False, "error": exc.message}
    except PydanticValidationError:  # saved before the combined filter was checked: this widget fails, not the report
        return {"ok": False, "error": "The filter and the numerator of this KPI cannot be combined (too long)"}


def _uid(viewer: Viewer) -> uuid.UUID | None:
    """The user a filter's ``me`` and ``watched`` refer to (a system reader has none)."""
    return viewer.id if isinstance(viewer, User) else None


def _evaluate(db: Session, project: Project, w: Widget, *, viewer: Viewer) -> dict[str, Any]:
    if w.type == "markdown":
        return {"text": w.text}
    if w.type == "kpi":
        uid = _uid(viewer)
        if w.metric in ("sum", "avg"):
            return _aggregate(db, project, w, uid)
        base = count_items(db, project, w.filter, uid)
        if w.metric == "count":
            return {"value": base, "unit": "", "target": w.target,
                    "status": None if w.target is None else ("good" if base >= w.target else "bad")}
        num = count_items(db, project, _merge(w.filter, w.percent_of or ItemFilter()), uid)
        pct = round(100 * num / base) if base else 0
        return {"value": pct, "unit": "%", "numerator": num, "denominator": base, "target": w.target,
                "status": None if w.target is None else ("good" if pct >= w.target else "bad")}
    if w.type == "chart":
        labels = _Labels(db, project)
        dims = [w.group_by, *([w.stack_by] if w.stack_by else [])]
        for d in dims:
            check_dimension(d)
        if w.filter.variant:  # applicability is evaluated per item
            counted = [([labels.group_value(it, d) for d in dims], 1)
                       for it in select_items(db, project, w.filter, _uid(viewer))]
        else:
            counted = _grouped_counts(db, project, w.filter, dims, labels, _uid(viewer))
        groups: dict[str, dict[str, Any]] = {}
        stacks: dict[str, str] = {}
        total = 0
        for keys, n in counted:
            total += n
            (gk, gl) = keys[0]
            g = groups.setdefault(gk, {"key": gk, "label": gl, "total": 0, "series": defaultdict(int)})
            g["total"] += n
            if w.stack_by:
                sk, sl = keys[1]
                stacks[sk] = sl
                g["series"][sk] += n
        data = sorted(groups.values(), key=lambda g: (-g["total"], g["key"] == "-", g["label"].lower()))
        return {"group_by": w.group_by, "stack_by": w.stack_by, "chart": w.chart, "total": total,
                "groups": [{"key": g["key"], "label": g["label"], "total": g["total"], "series": dict(g["series"])}
                           for g in data],
                "stacks": [{"key": k, "label": v} for k, v in _stack_order(project, w.stack_by, stacks)]}
    if w.type == "table":
        if w.filter.variant:  # applicability is evaluated per item: select, then sort and cut in Python
            selected = select_items(db, project, w.filter, _uid(viewer))
            order = {"key": lambda i: (i.type_key, i.seq), "title": lambda i: i.title.lower(),
                     "-updated": lambda i: -i.updated_at.timestamp(), "updated": lambda i: i.updated_at.timestamp(),
                     "state": lambda i: (i.state or "", i.seq)}
            selected.sort(key=order.get(w.sort, order["key"]))
            items, total = selected[: w.limit], len(selected)
        else:
            stmt = _statement(project, w.filter, db, _uid(viewer)).options(*_HEAVY)
            items = list(db.execute(stmt.order_by(*_TABLE_ORDER.get(w.sort, _TABLE_ORDER["key"])())
                                    .limit(w.limit)).scalars())
            total = count_items(db, project, w.filter, _uid(viewer))
        labels = _Labels(db, project)
        rows = []
        for it in items:
            row: dict[str, Any] = {}
            for col in w.columns:
                if col == "key":
                    row[col] = it.key
                elif col == "title":
                    row[col] = it.title
                elif col == "type":
                    row[col] = labels.group_value(it, "type")[1]
                elif col == "state":
                    row[col] = labels.group_value(it, "state")[1]
                elif col == "version":
                    row[col] = it.version_label
                elif col == "owner":
                    row[col] = labels.group_value(it, "owner")[1]
                elif col == "updated":
                    row[col] = it.updated_at.isoformat()
                elif col == "applicability":
                    row[col] = it.applicability
                elif col.startswith("field:"):
                    row[col] = labels.group_value(it, col)[1]
                else:
                    raise ValidationFailed(f"Unknown column '{col}'")
            rows.append(row)
        return {"columns": w.columns, "rows": rows, "total": total}
    if w.type == "trend":
        return _trend(db, project, w, _uid(viewer))
    if w.type == "coverage":
        type_key = w.coverage_type or next(
            (t.key for t in project.model.item_types if t.category == "requirement"), None)
        if not type_key:
            raise ValidationFailed("No requirement type to compute coverage for")
        items_svc.item_type(project, type_key)
        cov = verification.coverage(db, project, type_key, w.variant, viewer=viewer)
        gaps = [r for r in cov["rows"] if r["verification"] != "passed"][:20]
        return {**{k: v for k, v in cov.items() if k != "rows"}, "label": project.model.item_type(type_key).label,
                "gaps": gaps}
    if w.type == "matrix":
        if not (w.rows and w.cols):
            raise ValidationFailed("Choose row and column types for the matrix")
        return _matrix(db, project, w.rows, w.cols)
    if w.type == "maturity":
        rows = verification.maturity(db, project, None, w.variant, viewer=viewer)
        summary = {k: sum(1 for r in rows if r[k] == "done") for k in ("specified", "realised", "verified",
                                                                         "validated")}
        return {"total": len(rows), "done": summary, "rows": rows[:100]}
    if w.type == "reuse":
        return kpis.reuse(db, project)
    if w.type == "change_lead_time":
        return kpis.change_lead_time(db, project, w.change_types or None, w.interval, w.periods)
    if w.type == "retest_effort":
        return kpis.retest_effort(db, project, w.variant)
    if w.type == "variant_ratio":
        return kpis.variant_ratio(db, project)
    raise ValidationFailed(f"Unknown widget type '{w.type}'")


def _period_starts(interval: str, periods: int) -> list:
    now = utcnow()
    if interval == "month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        out = []
        y, m = start.year, start.month
        for _ in range(periods):
            out.append(start.replace(year=y, month=m))
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        return list(reversed(out))
    start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return [start - timedelta(weeks=i) for i in reversed(range(periods))]


def _trend(db: Session, project: Project, w: Widget, user_id: uuid.UUID | None = None) -> dict[str, Any]:
    items = select_items(db, project, w.filter, user_id)
    ids = [i.id for i in items]
    starts = _period_starts(w.interval, w.periods)
    trunc = func.date_trunc(w.interval, func.timezone("UTC", Item.created_at))
    series: dict[str, dict[str, int]] = {}
    if not ids:
        return {"periods": [s.date().isoformat() for s in starts], "series": {s: [0] * len(starts) for s in w.series}}

    def bucket(rows: list[tuple[Any, int]]) -> dict[str, int]:
        return {r[0].date().isoformat(): r[1] for r in rows if r[0] is not None}

    if "created" in w.series:
        series["created"] = bucket(db.execute(
            select(trunc, func.count()).where(Item.id.in_(ids)).group_by(trunc)).all())
    if "released" in w.series:
        released_states = {(t.key, s.key) for t in project.model.item_types
                           for wf in [project.model.workflow(t.workflow)] if wf for s in wf.states if s.released}
        rt = func.date_trunc(w.interval, func.timezone("UTC", WorkflowEvent.created_at))
        rows = db.execute(select(rt, WorkflowEvent.to_state, Item.type_key, func.count())
                          .join(Item, Item.id == WorkflowEvent.item_id)
                          .where(WorkflowEvent.item_id.in_(ids)).group_by(rt, WorkflowEvent.to_state, Item.type_key)
                          ).all()
        agg: dict[str, int] = defaultdict(int)
        for period, state, type_key, n in rows:
            if (type_key, state) in released_states and period is not None:
                agg[period.date().isoformat()] += n
        series["released"] = dict(agg)
    if "changed" in w.series:
        vt = func.date_trunc(w.interval, func.timezone("UTC", ItemVersion.created_at))
        series["changed"] = bucket(db.execute(
            select(vt, func.count()).where(ItemVersion.item_id.in_(ids), ItemVersion.version_no > 1)
            .group_by(vt)).all())
    labels = [s.date().isoformat() for s in starts]
    out: dict[str, list[int]] = {}
    for name, counts in series.items():
        values = [counts.get(lbl, 0) for lbl in labels]
        if w.cumulative:
            before = sum(v for k, v in counts.items() if k < labels[0])
            acc = before
            values = [acc := acc + v for v in values]
        out[name] = values
    return {"periods": labels, "series": out, "interval": w.interval, "cumulative": w.cumulative}


def _matrix(db: Session, project: Project, rows_type: str, cols_type: str) -> dict[str, Any]:
    for t in (rows_type, cols_type):
        items_svc.item_type(project, t)
    return links_svc.matrix(db, project, rows_type, cols_type)


# --- export ------------------------------------------------------------------------------------------


def export_xlsx(db: Session, project: Project, report: Report, *, viewer: Viewer,
                marking: Stamp | None = None) -> bytes:
    """The report as a workbook. ``marking``: the information classification in the sheets' page header and footer,
    in the workbook's category property and as a line of the summary sheet."""
    wb = Workbook()
    summary = wb.active
    summary.title = "Report"
    summary.append([escape_cell(report.title)])
    summary.append([escape_cell(f"Project {project.key} — generated {utcnow():%Y-%m-%d %H:%M} UTC")])
    if marking is not None:
        summary.append([escape_cell(marking.text)])
    summary.append([])
    used_titles: set[str] = {"Report"}
    for raw in report.widgets:
        w = Widget.model_validate(raw)
        data = evaluate(db, project, w, viewer=viewer)
        title = (w.title or w.type)[:28]
        name, n = title, 2
        while name in used_titles:
            name, n = f"{title[:25]} {n}", n + 1
        used_titles.add(name)
        if not data.get("ok"):
            summary.append([escape_cell(w.title or w.type), "error", escape_cell(data.get("error"))])
            continue
        if w.type == "kpi":
            summary.append([escape_cell(w.title or "KPI"), escape_cell(data["value"]),
                            escape_cell(data.get("unit", ""))])
            continue
        if w.type == "markdown":
            continue
        ws = wb.create_sheet(_sheet_name(name))
        for row in _rows_for_sheet(w, data):
            ws.append([_cell(v) for v in row])
    stamp_workbook(wb, marking)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _sheet_name(name: str) -> str:
    return "".join(ch for ch in name if ch not in "[]:*?/\\") or "Sheet"


def _cell(v: Any) -> Any:
    """A table cell for the workbook: lists joined, text never a formula (escape_cell)."""
    if isinstance(v, (list, dict)):
        v = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
    return escape_cell(v)


def _rows_for_sheet(w: Widget, d: dict[str, Any]) -> list[list[Any]]:
    if w.type == "chart":
        stacks = [s["key"] for s in d["stacks"]]
        out = [[w.group_by, "total", *[s["label"] for s in d["stacks"]]]]
        out += [[g["label"], g["total"], *[g["series"].get(s, 0) for s in stacks]] for g in d["groups"]]
        return out
    if w.type == "table":
        return [d["columns"], *[[r.get(c) for c in d["columns"]] for r in d["rows"]]]
    if w.type == "trend":
        names = list(d["series"])
        return [["period", *names], *[[p, *[d["series"][n][i] for n in names]] for i, p in enumerate(d["periods"])]]
    if w.type == "matrix":
        cols = d["cols"]
        cells = {(c["row"], c["col"]) for c in d["cells"]}
        return [["", *[c["key"] for c in cols]],
                *[[r["key"], *["x" if (r["id"], c["id"]) in cells else "" for c in cols]] for r in d["rows"]]]
    rows = d.get("rows") or d.get("variants") or d.get("gaps") or []
    if not rows:
        return [[k, v] for k, v in d.items() if k != "ok"]
    keys = list(rows[0].keys())
    return [keys, *[[r.get(k) for k in keys] for r in rows]]
