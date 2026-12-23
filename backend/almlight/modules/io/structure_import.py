"""Structure import: a parts list from a spreadsheet becomes a multi-level structure with quantities.

The generic table import (``tabular.import_rows``) stays one row = one item. This module adds what a structure needs
and keeps the rules in one place:

* **Hierarchy** from a ``level`` column (1 = directly below the chosen parent, a row at level N is a child of the
  nearest row above it at level N-1) *or* a ``parent`` column (a key, a file-local ``#key`` or empty = the chosen
  parent) - never both. A ``level`` column whose cells are whole numbers is the structure level; a column of that name
  that holds words is still the item field of that name (``system_element`` has one).
* **Lines**: every ``line.<attribute>`` column is an attribute of the structural link (quantity, unit, find number,
  effectivity ...), validated against the attribute definitions of that link type; ``line.applicability`` is the
  variant expression of the line.
* **Keys**: ``#name`` is file-local (always a new item, never an existing one; the same ``#name`` again is the same
  item - one more line below another parent), an existing key of the project is updated / referenced, ``PROJ:KEY`` is
  a reference-only line to an item of another project the importing user can read.

The functions here only read and validate; ``tabular.import_rows`` creates and updates, all or nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.errors import ValidationFailed
from almlight.modules.identity.models import User
from almlight.modules.io.xlsx_safe import parse_decimal
from almlight.modules.items.fields import normalize_fields
from almlight.modules.items.models import Item
from almlight.modules.projects.access import has_role
from almlight.modules.projects.metamodel import LinkTypeDef
from almlight.modules.projects.models import Project
from almlight.modules.variants.expressions import normalize as normalize_expr

LINE_PREFIX = "line."
LINE_APPLICABILITY = "applicability"
LOCAL_PREFIX = "#"
_WHOLE = re.compile(r"\d+")


@dataclass
class Line:
    """The data of one structure line, validated: attributes of the structural link and its variant expression."""

    attributes: dict[str, Any] = field(default_factory=dict)
    applicability: str | None = None

    def __bool__(self) -> bool:
        return bool(self.attributes) or self.applicability is not None

    def same_as(self, link: Any) -> bool:
        """The existing ``link`` already carries these values (a re-import then leaves it, and its parent, alone)."""
        have = link.attributes or {}
        return (all(have.get(k) == v for k, v in self.attributes.items())
                and (self.applicability is None or self.applicability == link.applicability))


@dataclass
class Structure:
    link: LinkTypeDef
    mode: str  # "level" | "parent" | "flat" (every row directly below the chosen parent)
    parent: Item | None  # the chosen parent: level 1 / an empty parent cell
    line_columns: dict[str, str] = field(default_factory=dict)  # column -> attribute key (or LINE_APPLICABILITY)


def default_link(project: Project, name: str | None) -> LinkTypeDef:
    """The structural link type of the lines: the one asked for (it must be structural), else the first structural
    type that defines a ``quantity`` attribute, else the first structural type (of the default structure view when the
    model has views)."""
    structural = [lt for lt in project.model.link_types if lt.structural]
    if name:
        lt = next((x for x in structural if x.key == name), None)
        if lt is None:
            raise ValidationFailed(f"'{name}' is not a structural link type of this project",
                                   {"structural": [x.key for x in structural]})
        return lt
    if not structural:
        raise ValidationFailed("This project's model has no structural link type")
    scope = [lt for lt in structural if lt.key in project.model.default_scope_links()] or structural
    return next((lt for lt in scope if any(a.key == "quantity" for a in lt.attributes)), scope[0])


def is_local(key: str) -> bool:
    return key.startswith(LOCAL_PREFIX)


def split_reference(project: Project, key: str) -> tuple[str | None, str]:
    """``PROJ:KEY`` -> (``PROJ``, ``KEY``); a key of the project itself written with its own prefix is a plain key."""
    if is_local(key) or ":" not in key:
        return None, key
    other, item_key = (p.strip() for p in key.split(":", 1))
    if other == project.key:
        return None, item_key
    return other, item_key


def _level_column(rows: list[dict[str, Any]]) -> bool:
    values = [r.get("level", "") for r in rows if r.get("level")]
    return bool(values) and any(_WHOLE.fullmatch(v) for v in values)


def is_hidden_line(project: Project, row: dict[str, Any]) -> bool:
    """A line the BOM export wrote for an item the exporting reader cannot read: no key, type or title, only the other
    project in the ``project`` column. It is skipped on import (and reported), never created or refused."""
    other = (row.get("project") or "").strip().upper()
    return bool(other) and other != project.key and not (row.get("key") or row.get("type") or row.get("title"))


def prepare(db: Session, project: Project, rows: list[dict[str, Any]], *, structure_link: str | None,
            default_parent: str | None) -> tuple[Structure | None, list[dict[str, Any]]]:
    """Decide whether the file is a structure and check it as a whole. Returns ``(None, rows)`` for an ordinary item
    table. Problems of the file itself (both ``level`` and ``parent``, an unknown ``line.`` column, no parent to
    start from) are refused before any row is read; per-row problems are reported per row by the import."""
    columns = {k for r in rows for k in r if not k.startswith("__")}
    line_cols = sorted(c for c in columns if c.startswith(LINE_PREFIX))
    level = _level_column(rows)
    if not (level or line_cols or structure_link):
        return None, rows
    if level and "parent" in columns:
        raise ValidationFailed("Use either a 'level' column or a 'parent' column, not both",
                               {"reason": "level_and_parent"})
    lt = default_link(project, structure_link)
    known = {a.key.lower(): a.key for a in lt.attributes}
    known[LINE_APPLICABILITY] = LINE_APPLICABILITY
    unknown = [c for c in line_cols if c[len(LINE_PREFIX):] not in known]
    if unknown:
        raise ValidationFailed(
            f"Unknown line column(s) {', '.join(unknown)}: the link type '{lt.label}' defines "
            f"{', '.join(LINE_PREFIX + k for k in known)}", {"reason": "unknown_line_column", "columns": unknown})
    parent = None
    if default_parent:
        parent = db.execute(select(Item).where(
            Item.project_id == project.id, Item.key == default_parent.strip().upper(), Item.deleted_at.is_(None)
        )).scalar_one_or_none()
        if parent is None:
            raise ValidationFailed(f"parent '{default_parent}' not found")
    mode = "level" if level else "parent" if "parent" in columns else "flat"
    if mode != "parent" and parent is None:
        raise ValidationFailed("Choose the item the lines are placed below (the parent): a 'level' column starts at "
                               "that item, and so does a file with line columns but no 'parent' column",
                               {"reason": "parent_required"})
    out = rows
    if level:
        out = []
        for r in rows:
            raw = r.get("level", "")
            copy = {k: v for k, v in r.items() if k != "level"}
            if is_hidden_line(project, r):
                copy["__hidden__"] = True
            if not _WHOLE.fullmatch(raw) or int(raw) < 1:
                copy["__error__"] = ("invalid_level", "The level must be a whole number from 1" if raw
                                     else "The level is missing")
            else:
                copy["__level__"] = int(raw)
            out.append(copy)
    if not level:
        out = [{**r, "__hidden__": True} if is_hidden_line(project, r) else r for r in rows]
    return Structure(lt, mode, parent, {c: c[len(LINE_PREFIX):] for c in line_cols}), out


def line_of(db: Session, st: Structure, row: dict[str, Any]) -> Line:
    """The line data of a row, validated against the attribute definitions of the link type. An empty cell leaves
    the attribute alone (as an empty field cell does for an item)."""
    defs = {a.key.lower(): a for a in st.link.attributes}
    raw: dict[str, Any] = {}
    line = Line()
    for col, name in st.line_columns.items():
        value = row.get(col, "")
        if value == "":
            continue
        if name == LINE_APPLICABILITY:
            line.applicability = normalize_expr(value)
            continue
        attr = defs[name]
        if attr.type in ("number", "integer") and (number := parse_decimal(value)) is not None:
            value = number  # decimal comma, as a German Excel writes it
        raw[attr.key] = value
    line.attributes = normalize_fields(db, [defs[k.lower()] for k in raw], raw, what="link attribute")
    return line


def foreign_item(db: Session, actor: User, project: Project, key: str) -> Item:
    """The item behind ``PROJ:KEY``. An unknown project, a project the user cannot read and an unknown key give the
    same error, so that the import does not tell whether something exists."""
    other_key, item_key = split_reference(project, key)
    not_found = ValidationFailed(f"reference '{key}' not found", {"reason": "reference_not_found"})
    other = db.execute(select(Project).where(Project.key == (other_key or "").upper())).scalar_one_or_none()
    if other is None or not has_role(db, other, actor, "viewer"):
        raise not_found
    item = db.execute(select(Item).where(Item.project_id == other.id, Item.key == item_key.upper(),
                                         Item.deleted_at.is_(None))).scalar_one_or_none()
    if item is None:
        raise not_found
    return item


def check_same_item(item: Item, row: dict[str, Any]) -> None:
    """The same ``#key`` again is the same item: a different type or title is a mistake in the file."""
    if row.get("type") and row["type"] != item.type_key:
        raise ValidationFailed(f"{row['key']} is {item.type_key} in an earlier row, not {row['type']}")
    if row.get("title") and row["title"].strip() != item.title:
        raise ValidationFailed(f"{row['key']} has the title '{item.title}' in an earlier row, not '{row['title']}'")
