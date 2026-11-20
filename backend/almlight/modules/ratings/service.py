"""Rating matrices: every ``matrix`` field of the information model is one heat map.

Read only. The counts come from the stored *inputs* (the row and column values of the items of one project) and the
configured table; nothing is written and no other project is looked at.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.errors import NotFound
from almlight.core.i18n import label
from almlight.modules.items.models import Item
from almlight.modules.projects.metamodel import FieldDef, ItemTypeDef
from almlight.modules.projects.models import Project

MAX_CELL_KEYS = 25


def matrix_fields(project: Project) -> list[tuple[ItemTypeDef, FieldDef]]:
    return [(t, f) for t in project.model.item_types for f in t.fields if f.matrix]


def _options(project: Project, field: FieldDef, locale: str) -> list[dict[str, Any]]:
    return [{"key": o.key, "label": label(project, o.label, locale), "color": o.color} for o in field.options]


def _axis(project: Project, t: ItemTypeDef, key: str, locale: str) -> dict[str, Any]:
    f = t.field(key)
    assert f is not None  # the model validation guarantees the axis exists
    return {"field": f.key, "label": label(project, f.label, locale), "options": _options(project, f, locale)}


def header(project: Project, t: ItemTypeDef, f: FieldDef, locale: str) -> dict[str, Any]:
    assert f.matrix is not None
    return {"type": t.key, "type_label": label(project, t.label, locale), "field": f.key,
            "label": label(project, f.label, locale), "rows": _axis(project, t, f.matrix.rows, locale),
            "cols": _axis(project, t, f.matrix.cols, locale), "results": _options(project, f, locale),
            "table": f.matrix.table, "after": f.matrix.after}


def _items(db: Session, project: Project, t: ItemTypeDef, include_obsolete: bool) -> list[Item]:
    items = db.execute(select(Item).where(Item.project_id == project.id, Item.type_key == t.key,
                                          Item.deleted_at.is_(None)).order_by(Item.seq)).scalars().all()
    wf = project.model.workflow_for(t.key)
    if include_obsolete or wf is None:
        return list(items)
    return [i for i in items if (st := wf.state(i.state)) is None or st.category != "obsolete"]


def _tally(items: list[Item], f: FieldDef) -> tuple[dict[str, dict[str, dict[str, Any]]], int, int]:
    """(cells, unrated, stale) for the items: a cell needs both inputs to be options of their fields."""
    assert f.matrix is not None
    m = f.matrix
    cells: dict[str, dict[str, dict[str, Any]]] = {}
    unrated = stale = 0
    for it in items:
        row, col = it.fields.get(m.rows), it.fields.get(m.cols)
        expected = m.table.get(row, {}).get(col) if isinstance(row, str) and isinstance(col, str) else None
        if it.fields.get(f.key) != expected:
            stale += 1
        if expected is None:
            unrated += 1
            continue
        cell = cells.setdefault(row, {}).setdefault(col, {"count": 0, "keys": []})
        cell["count"] += 1
        if len(cell["keys"]) < MAX_CELL_KEYS:
            cell["keys"].append(it.key)
    return cells, unrated, stale


def overview(db: Session, project: Project, locale: str) -> dict[str, Any]:
    fields = matrix_fields(project)
    out = []
    loaded: dict[str, list[Item]] = {}  # the items of a type are read once, however many matrix fields it has
    for t, f in fields:
        if t.key not in loaded:
            loaded[t.key] = _items(db, project, t, False)
        items = loaded[t.key]
        _, unrated, _ = _tally(items, f)
        out.append({**header(project, t, f, locale), "rated": len(items) - unrated, "unrated": unrated})
    return {"enabled": bool(fields), "matrices": out}


def detail(db: Session, project: Project, type_key: str, field_key: str, locale: str,
           include_obsolete: bool) -> dict[str, Any]:
    t = project.model.item_type(type_key)
    f = t.field(field_key) if t else None
    if t is None or f is None or f.matrix is None:
        raise NotFound(f"Rating matrix '{type_key}.{field_key}' not found")
    items = _items(db, project, t, include_obsolete)
    cells, unrated, stale = _tally(items, f)
    return {**header(project, t, f, locale), "cells": cells, "rated": len(items) - unrated, "unrated": unrated,
            "stale": stale, "include_obsolete": include_obsolete}
