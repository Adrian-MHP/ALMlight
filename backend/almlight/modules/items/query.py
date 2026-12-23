"""Item queries: structured filter conditions and a Polarion-like query language.

A query is free text plus a list of **conditions** ``{field, op, values, not}``. Fields are built-in properties
(``type``, ``state``, ``owner``, ``created`` …), traceability (``link.<type>.out|in``), planning (``release``) or a
custom field of the information model (``field.<key>``). The query language is a readable form of the same
conditions, close to what Polarion users type:

    type:system_requirement state:(draft OR in_review) priority:must NOT link.verifies.in:* updated:[-30d TO *]

Clauses are combined with AND (``AND`` may be written or left out); ``OR`` combines values inside parentheses;
``NOT`` (or a leading ``-``) negates a clause; ``field:*`` means "has a value"; ``[a TO b]`` is a range (``*`` =
open end); dates accept ``YYYY-MM-DD``, ``today`` and relative values like ``-7d``, ``+2w``, ``-3m``; user fields
accept user names, ``me`` and ``none``. Words without a field search key, title and text.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import ColumnElement, Numeric, String, and_, case, cast, exists, false, func, not_, or_, select, true
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import aliased

from almlight.core.errors import ValidationFailed
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects.metamodel import FieldDef
from almlight.modules.projects.models import Project

OPS = ("in", "contains", "between", "exists", "is", "match")
MAX_CONDITIONS = 40
MAX_VALUES = 500
MAX_LINK_DEPTH = 2  # how deep a link condition may contain further link conditions on the far end
MAX_NESTING = 8  # groups inside groups; in the query language also parentheses, NOT chains and braces in total
MAX_QUERY_LENGTH = 4000  # characters of a query in the query language
MAX_COND_LENGTH = 200_000  # characters of a JSON condition list


class Condition(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    field: str = Field(max_length=120)
    op: str = "in"
    values: list[Any] = Field(default_factory=list, max_length=MAX_VALUES)
    negate: bool = Field(default=False, alias="not")
    # op "match" on a link field: conditions the far end of the link has to satisfy (AND-combined)
    match: list[Node] | None = Field(default=None, max_length=MAX_CONDITIONS)

    @model_validator(mode="after")
    def _match_rules(self) -> Condition:
        if self.op == "match":
            if not self.field.startswith("link."):
                raise ValueError("'match' needs a link field (link.<type>.out or link.<type>.in)")
            if not self.match:
                raise ValueError("'match' needs conditions on the far end of the link")
        elif self.match is not None:
            raise ValueError("'match' conditions belong to op 'match'")
        if link_depth([self]) > MAX_LINK_DEPTH:
            raise ValueError(f"link conditions can be nested at most {MAX_LINK_DEPTH} levels deep")
        return self

    def dump(self) -> dict[str, Any]:
        out: dict[str, Any] = {"field": self.field, "op": self.op, "values": self.values}
        if self.match is not None:
            out["match"] = [n.dump() for n in self.match]
        if self.negate:
            out["not"] = True
        return out


@dataclass(frozen=True)
class FieldInfo:
    """What a query field is: its kind decides operators and value parsing."""

    name: str      # as written in the query language
    kind: str      # enum | user | text | number | date | bool | link | release | multi
    label: str
    custom: FieldDef | None = None


BUILTIN: dict[str, tuple[str, str]] = {
    "type": ("enum", "Type"),
    "state": ("enum", "Status"),
    "category": ("enum", "Status category"),
    "owner": ("user", "Owner"),
    "author": ("user", "Created by"),
    "created": ("date", "Created"),
    "updated": ("date", "Updated"),
    "key": ("enum", "Key"),
    "title": ("text", "Title"),
    "text": ("text", "Text"),
    "revision": ("enum", "Revision"),
    "applicability": ("text", "Applicability"),
    "released": ("bool", "Has a released version"),
    "frozen": ("bool", "Frozen"),
    "suspect": ("bool", "Has suspect links"),
    "watched": ("bool", "Watched by me"),
    "checkedout": ("bool", "Has checked-out files"),
    "attachments": ("bool", "Has files"),
    "commits": ("bool", "Has linked commits"),
    "commit": ("text", "Linked commit (hash)"),
    "release": ("release", "Planned in"),
    "document": ("enum", "Contained in"),
}
_KIND_OF_FIELD = {"enum": "enum", "user": "user", "string": "text", "text": "text", "url": "text", "integer": "number",
                  "number": "number", "date": "date", "boolean": "bool", "multienum": "multi", "tags": "multi"}


def custom_fields(project: Project) -> dict[str, FieldDef]:
    """Custom fields across all item types (first definition of a key wins)."""
    out: dict[str, FieldDef] = {}
    for t in project.model.item_types:
        for f in t.fields:
            if f.type not in ("steps", "diagram", "keyvalue"):  # nothing a query can compare against
                out.setdefault(f.key, f)
    return out


def field_info(project: Project, name: str) -> FieldInfo:
    if name.startswith("field."):
        key = name[6:]
        f = custom_fields(project).get(key)
        if f is None:
            raise ValidationFailed(f"Unknown field '{key}'", {"field": name})
        return FieldInfo(name, _KIND_OF_FIELD.get(f.type, "text"), f.label, f)
    if name.startswith("link."):
        parts = name.split(".")
        if len(parts) != 3 or parts[2] not in ("in", "out") or project.model.link_type(parts[1]) is None:
            raise ValidationFailed(f"Unknown link filter '{name}' (use link.<type>.out or link.<type>.in)",
                                   {"field": name})
        lt = project.model.link_type(parts[1])
        return FieldInfo(name, "link", lt.label if parts[2] == "out" else lt.reverse_label)
    if name in BUILTIN:
        kind, label = BUILTIN[name]
        return FieldInfo(name, kind, label)
    raise ValidationFailed(f"Unknown query field '{name}'", {"field": name})


# --- values ---------------------------------------------------------------------------------------------------

_REL = re.compile(r"^([+-]\d{1,4})([dwmy])$")


def resolve_date(value: Any) -> date | None:
    if value in (None, "", "*"):
        return None
    s = str(value).strip().lower()
    today = datetime.now(UTC).date()
    if s == "today":
        return today
    m = _REL.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        days = {"d": 1, "w": 7, "m": 30, "y": 365}[unit] * n
        return today + timedelta(days=days)
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        raise ValidationFailed(f"'{value}' is not a date (YYYY-MM-DD, today, -7d, +2w, -3m)") from None


def _number(value: Any) -> float | None:
    if value in (None, "", "*"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValidationFailed(f"'{value}' is not a number") from None


def _bool(values: list[Any]) -> bool:
    v = values[0] if values else True
    if isinstance(v, bool):
        return v
    s = str(v).lower()
    if s in ("true", "yes", "1"):
        return True
    if s in ("false", "no", "0"):
        return False
    raise ValidationFailed(f"'{v}' is not true or false")


# --- SQL ------------------------------------------------------------------------------------------------------


@dataclass
class Context:
    project: Project
    user_id: uuid.UUID | None
    db: Any
    # the item entity conditions apply to: Item, or an alias of it for the far end of a link condition
    ent: Any = Item


def _user_ids(ctx: Context, values: list[Any]) -> tuple[list[uuid.UUID], bool]:
    """User values: ids, user names, ``me``; ``none`` is returned as a flag."""
    from almlight.modules.identity.models import User

    ids: list[uuid.UUID] = []
    names: list[str] = []
    none = False
    for v in values:
        s = str(v).strip()
        if s.lower() == "none":
            none = True
        elif s.lower() == "me":
            if ctx.user_id:
                ids.append(ctx.user_id)
        else:
            try:
                ids.append(uuid.UUID(s))
            except ValueError:
                names.append(s.lower())
    if names:
        ids += list(ctx.db.execute(select(User.id).where(func.lower(User.username).in_(names))).scalars())
    return ids, none


def _contains(col: Any, values: list[Any]) -> ColumnElement[bool]:
    terms = [str(v) for v in values if str(v).strip()]
    if not terms:
        return true()
    escaped = [t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for t in terms]
    return or_(*[col.ilike(f"%{t}%") for t in escaped])


def _date_range(col: Any, values: list[Any]) -> ColumnElement[bool]:
    lo = resolve_date(values[0] if values else None)
    hi = resolve_date(values[1] if len(values) > 1 else None)
    parts = []
    if lo:
        parts.append(col >= datetime.combine(lo, datetime.min.time(), tzinfo=UTC))
    if hi:
        parts.append(col < datetime.combine(hi + timedelta(days=1), datetime.min.time(), tzinfo=UTC))
    return and_(*parts) if parts else true()


def _state_pairs(project: Project, pred, E: Any = Item) -> ColumnElement[bool]:
    """Items whose (type, state) satisfies ``pred(state_def)``."""
    clauses = []
    for t in project.model.item_types:
        wf = project.model.workflow_for(t.key)
        if wf is None:
            continue
        states = [s.key for s in wf.states if pred(s)]
        if states:
            clauses.append(and_(E.type_key == t.key, E.state.in_(states)))
    return or_(*clauses) if clauses else false()


def _custom(ctx: Context, info: FieldInfo, c: Condition) -> ColumnElement[bool]:
    E = ctx.ent
    key = info.custom.key  # type: ignore[union-attr]
    el = E.fields[key]
    txt = el.astext
    if c.op == "exists":
        has = and_(E.fields.has_key(key), func.jsonb_typeof(el) != "null")
        return has if _bool(c.values or [True]) else not_(has)
    kind = info.kind
    if kind == "number":
        num = case((func.jsonb_typeof(el) == "number", txt.cast(Numeric)), else_=None)
        if c.op == "between":
            lo = _number(c.values[0] if c.values else None)
            hi = _number(c.values[1] if len(c.values) > 1 else None)
            parts = [num.is_not(None)]
            if lo is not None:
                parts.append(num >= lo)
            if hi is not None:
                parts.append(num <= hi)
            return and_(*parts)
        nums = [_number(v) for v in c.values]
        return num.in_([n for n in nums if n is not None])
    if kind == "date":
        if c.op == "between":
            lo = resolve_date(c.values[0] if c.values else None)
            hi = resolve_date(c.values[1] if len(c.values) > 1 else None)
            parts = [txt.is_not(None)]
            if lo:
                parts.append(txt >= lo.isoformat())
            if hi:
                parts.append(txt <= hi.isoformat() + "T99")  # a date or a timestamp on that day
            return and_(*parts)
        return func.substr(txt, 1, 10).in_([resolve_date(v).isoformat() for v in c.values if resolve_date(v)])
    if kind == "bool":
        return E.fields.contains({key: _bool(c.values)})
    if kind == "multi":
        vals = [str(v) for v in c.values]
        return el.op("?|")(cast(vals, ARRAY(String)))
    if kind == "user":
        ids, none = _user_ids(ctx, c.values)
        parts = [txt.in_([str(i) for i in ids])] if ids else []
        if none:
            parts.append(not_(E.fields.has_key(key)))
        return or_(*parts) if parts else false()
    if c.op == "contains" or kind == "text":
        return _contains(txt, c.values)
    return txt.in_([str(v) for v in c.values])


def _contained_in(project: Project, c: Condition, E: Any = Item) -> ColumnElement[bool]:
    """Items below a document or section (any depth, along the structural links), or below any parent (``*``)."""
    structural = project.model.structural_link_types()
    if not structural:
        return false()
    if c.op == "exists":
        parented = E.id.in_(select(Link.target_id).where(Link.type_key.in_(structural), Link.deleted_at.is_(None)))
        return parented if _bool(c.values or [True]) else not_(parented)
    keys = [str(v).upper() for v in c.values if str(v).strip()]
    if not keys:
        return false()
    roots = select(Item.id).where(Item.project_id == project.id, Item.key.in_(keys))
    tree = select(Link.target_id.label("id")).where(
        Link.source_id.in_(roots), Link.type_key.in_(structural), Link.deleted_at.is_(None)
    ).cte(f"doc_tree_{uuid.uuid4().hex[:8]}", recursive=True)
    tree = tree.union(select(Link.target_id).join(tree, Link.source_id == tree.c.id).where(
        Link.type_key.in_(structural), Link.deleted_at.is_(None)))
    return E.id.in_(select(tree.c.id))


def _far_end(ctx: Context, name: str, c: Condition) -> ColumnElement[bool]:
    """``link.<type>.<dir>:{…}``: the item has a live link of that type whose far end — an item of **this project**,
    not deleted — satisfies every nested condition. A far end in another project never matches, so nothing about
    it can be learned from the result. ``NOT`` of it also holds for items without any such link."""
    _, lt, direction = name.split(".")
    own, other = (Link.source_id, Link.target_id) if direction == "out" else (Link.target_id, Link.source_id)
    far = aliased(Item)
    sub = Context(ctx.project, ctx.user_id, ctx.db, far)
    nested = [node_sql(sub, n) for n in (c.match or [])]
    return exists(
        select(Link.id).select_from(Link).join(far, far.id == other).where(
            own == ctx.ent.id, Link.type_key == lt, Link.deleted_at.is_(None),
            far.project_id == ctx.project.id, far.deleted_at.is_(None), *nested)
    ).correlate(ctx.ent)


def condition_sql(ctx: Context, c: Condition) -> ColumnElement[bool]:
    if c.op not in OPS:
        raise ValidationFailed(f"Unknown operator '{c.op}' (one of {', '.join(OPS)})")
    project, E = ctx.project, ctx.ent
    info = field_info(project, c.field)
    name, vals = info.name, c.values
    if info.custom is not None:
        expr = _custom(ctx, info, c)
    elif info.kind == "link" and c.op == "match":
        expr = _far_end(ctx, name, c)
    elif info.kind == "link":
        _, lt, direction = name.split(".")
        own, other = (Link.source_id, Link.target_id) if direction == "out" else (Link.target_id, Link.source_id)
        linked = select(own).where(Link.type_key == lt, Link.deleted_at.is_(None))
        if c.op == "in" and vals:
            others = select(Item.id).where(Item.project_id == project.id,
                                           Item.key.in_([str(v).upper() for v in vals]))
            linked = linked.where(other.in_(others))
            expr = E.id.in_(linked)
        else:
            expr = E.id.in_(linked) if _bool(vals or [True]) else E.id.not_in(linked)
    elif name == "document":
        expr = _contained_in(project, c, E)
    elif name == "release":
        planned = select(Link.source_id).where(Link.type_key == project.model.semantics.planned_link,
                                               Link.deleted_at.is_(None))
        keys = [str(v).upper() for v in vals if str(v).lower() != "none"]
        if c.op == "exists":
            expr = E.id.in_(planned) if _bool(vals or [True]) else E.id.not_in(planned)
        else:
            parts = []
            if keys:
                rel = select(Item.id).where(Item.project_id == project.id, Item.key.in_(keys))
                parts.append(E.id.in_(planned.where(Link.target_id.in_(rel))))
            if any(str(v).lower() == "none" for v in vals):
                parts.append(E.id.not_in(planned))
            expr = or_(*parts) if parts else false()
    elif name == "type":
        expr = E.type_key.in_([str(v) for v in vals])
    elif name == "state":
        expr = E.state.in_([str(v) for v in vals])
    elif name == "category":
        cats = {str(v) for v in vals}
        expr = _state_pairs(project, lambda s: s.category in cats, E)
    elif name in ("owner", "author"):
        col = E.owner_id if name == "owner" else E.created_by
        if c.op == "exists":
            expr = col.is_not(None) if _bool(vals or [True]) else col.is_(None)
        else:
            ids, none = _user_ids(ctx, vals)
            parts = [col.in_(ids)] if ids else []
            if none:
                parts.append(col.is_(None))
            expr = or_(*parts) if parts else false()
    elif name in ("created", "updated"):
        expr = _date_range(E.created_at if name == "created" else E.updated_at, vals)
    elif name == "key":
        expr = E.key.in_([str(v).upper() for v in vals])
    elif name == "title":
        expr = _contains(E.title, vals)
    elif name == "text":
        terms = " ".join(str(v) for v in vals if str(v).strip())
        expr = or_(E.search.op("@@")(func.websearch_to_tsquery("simple", terms)), _contains(E.description, vals),
                   _contains(E.title, vals)) if terms else true()
    elif name == "revision":
        expr = E.revision.in_([str(v).upper() for v in vals])
    elif name == "applicability":
        if c.op == "exists":
            has = and_(E.applicability.is_not(None), E.applicability != "")
            expr = has if _bool(vals or [True]) else not_(has)
        else:
            expr = _contains(func.coalesce(E.applicability, ""), vals)
    elif name == "released":
        expr = E.released_version_id.is_not(None) if _bool(vals) else E.released_version_id.is_(None)
    elif name == "frozen":
        frozen = _state_pairs(project, lambda s: s.frozen, E)
        expr = frozen if _bool(vals) else not_(frozen)
    elif name == "suspect":
        sus = E.id.in_(select(Link.source_id).where(Link.suspect.is_(True), Link.deleted_at.is_(None)))
        expr = sus if _bool(vals) else not_(sus)
    elif name == "watched":
        from almlight.modules.notifications.models import Subscription

        w = E.id.in_(select(Subscription.item_id).where(Subscription.user_id == ctx.user_id))
        expr = w if _bool(vals) else not_(w)
    elif name == "checkedout":
        from almlight.modules.files.models import FileCheckout

        co = E.id.in_(select(FileCheckout.item_id))
        expr = co if _bool(vals) else not_(co)
    elif name == "attachments":
        has = func.jsonb_array_length(E.attachments) > 0
        expr = has if _bool(vals) else not_(has)
    elif name in ("commits", "commit"):  # linked revisions (Git)
        from almlight.modules.vcs.models import CommitLink, RepoCommit

        linked = select(CommitLink.item_id)
        prefixes = [str(v).strip().lower() for v in vals if str(v).strip() and str(v).strip() != "*"]
        if name == "commit" and c.op in ("contains", "in") and prefixes:
            linked = linked.join(RepoCommit, RepoCommit.id == CommitLink.commit_id).where(
                or_(*[RepoCommit.sha.like(f"{p}%") for p in prefixes]))
            expr = E.id.in_(linked)
        else:
            expr = E.id.in_(linked) if _bool(vals or [True]) else E.id.not_in(linked)
    else:  # pragma: no cover — guarded by field_info
        raise ValidationFailed(f"Unknown query field '{name}'")
    expr = func.coalesce(expr, False)
    return not_(expr) if c.negate else expr


class Group(BaseModel):
    """Conditions combined with OR (``{"or": [...]}``) or AND (``{"and": [...]}``), optionally negated."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    any_of: list[Node] | None = Field(default=None, alias="or", max_length=MAX_CONDITIONS)
    all_of: list[Node] | None = Field(default=None, alias="and", max_length=MAX_CONDITIONS)
    negate: bool = Field(default=False, alias="not")

    @model_validator(mode="after")
    def _one_kind(self) -> Group:
        if (self.any_of is None) == (self.all_of is None):
            raise ValueError("a group has either 'or' or 'and'")
        if not (self.any_of or self.all_of):
            raise ValueError("a group needs conditions")
        if group_depth(self) > MAX_NESTING:
            raise ValueError(f"groups can be nested at most {MAX_NESTING} levels deep")
        return self

    @property
    def kind(self) -> str:
        return "or" if self.any_of is not None else "and"

    @property
    def children(self) -> list[Node]:
        return self.any_of if self.any_of is not None else (self.all_of or [])

    def dump(self) -> dict[str, Any]:
        out: dict[str, Any] = {self.kind: [c.dump() for c in self.children]}
        if self.negate:
            out["not"] = True
        return out


Node = Condition | Group
Condition.model_rebuild()
Group.model_rebuild()


def leaves(nodes: list[Node]) -> list[Condition]:
    """Every field condition in a (nested) query, including those on the far end of link conditions — for
    validation (a field or link type unknown to the project is refused wherever it stands)."""
    out: list[Condition] = []
    for n in nodes:
        if isinstance(n, Group):
            out.extend(leaves(n.children))
        else:
            out.append(n)
            out.extend(leaves(n.match or []))
    return out


def group_depth(n: Node) -> int:
    """Groups inside groups (a link condition's own conditions start a new count)."""
    return 1 + max((group_depth(c) for c in n.children), default=0) if isinstance(n, Group) else 0


def link_depth(nodes: list[Node]) -> int:
    """How many link conditions are nested in each other: 0 without ``match``, 1 for ``link.x.in:{state:a}``."""
    deepest = 0
    for n in nodes:
        if isinstance(n, Group):
            deepest = max(deepest, link_depth(n.children))
        elif n.match:
            deepest = max(deepest, 1 + link_depth(n.match))
    return deepest


def node_sql(ctx: Context, n: Node, depth: int = 0) -> ColumnElement[bool]:
    if isinstance(n, Condition):
        return condition_sql(ctx, n)
    if depth > 8:
        raise ValidationFailed("Queries can be nested at most 8 levels deep")
    parts = [node_sql(ctx, c, depth + 1) for c in n.children]
    expr = or_(*parts) if n.kind == "or" else and_(*parts)
    return not_(expr) if n.negate else expr


def apply_conditions(stmt: Any, ctx: Context, conditions: list[Node]) -> Any:
    if len(leaves(conditions)) > MAX_CONDITIONS:
        raise ValidationFailed(f"At most {MAX_CONDITIONS} conditions")
    for c in conditions:
        stmt = stmt.where(node_sql(ctx, c))
    return stmt


def _node(raw: Any) -> Node:
    if isinstance(raw, dict) and ("or" in raw or "and" in raw):
        return Group.model_validate(raw)
    return Condition.model_validate(raw)


def parse_conditions(raw: Any) -> list[Node]:
    """Conditions from JSON (API parameter ``cond``, saved queries, boards): conditions and or/and groups."""
    import json

    if raw in (None, "", []):
        return []
    if isinstance(raw, str):
        if len(raw) > MAX_COND_LENGTH:
            raise ValidationFailed(f"The conditions are longer than {MAX_COND_LENGTH} characters")
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raise ValidationFailed("cond must be a JSON list of conditions") from None
        except RecursionError:
            raise ValidationFailed(_TOO_DEEP) from None
    if not isinstance(raw, list):
        raise ValidationFailed("cond must be a JSON list of conditions")
    if _raw_depth(raw) > MAX_NESTING * (MAX_LINK_DEPTH + 1):
        raise ValidationFailed(_TOO_DEEP)
    try:
        return [_node(x) for x in raw]
    except RecursionError:
        raise ValidationFailed(_TOO_DEEP) from None
    except Exception as exc:  # noqa: BLE001 — pydantic message is precise enough
        raise ValidationFailed(f"Invalid condition: {exc}") from None


_TOO_DEEP = "The conditions are nested too deeply"


def _raw_depth(raw: Any) -> int:
    """Nesting of lists and objects in decoded JSON, counted without recursion (a hostile input must not be able to
    exhaust the stack here)."""
    deepest, stack = 0, [(raw, 1)]
    while stack:
        node, level = stack.pop()
        if isinstance(node, (list, dict)):
            deepest = max(deepest, level)
            if deepest > 1000:
                return deepest
            stack.extend((c, level + 1) for c in (node.values() if isinstance(node, dict) else node))
    return deepest


def sort_expressions(project: Project, sort: str) -> list[Any] | None:
    """Ordering by a custom field (``field.<key>`` / ``-field.<key>``), numbers numerically."""
    desc = sort.startswith("-")
    name = sort.lstrip("-")
    if not name.startswith("field."):
        return None
    f = custom_fields(project).get(name[6:])
    if f is None:
        raise ValidationFailed(f"Unknown sort field '{name}'")
    el = Item.fields[f.key]
    if f.type in ("integer", "number"):
        expr: Any = case((func.jsonb_typeof(el) == "number", el.astext.cast(Numeric)), else_=None)
    elif f.type == "enum" and f.options:
        # an enum sorts by the order its options are declared in (low < medium < high), not by the key text
        expr = case(*[(el.astext == o.key, n) for n, o in enumerate(f.options)], else_=None)
    else:
        expr = el.astext
    expr = expr.desc().nulls_last() if desc else expr.asc().nulls_last()
    return [expr, Item.type_key, Item.seq]


# --- query language -------------------------------------------------------------------------------------------

_TOKEN = re.compile(r'\s*(?:(?P<q>"(?:[^"\\]|\\.)*")|(?P<p>[()\[\]{}:])|(?P<w>[^\s()\[\]{}:"]+))')


def _tokens(text: str) -> list[tuple[str, str, int]]:
    out, pos = [], 0
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        m = _TOKEN.match(text, pos)
        if not m:
            raise ValidationFailed(f"Cannot read the query at position {pos + 1}", {"position": pos})
        kind = "q" if m.group("q") else "p" if m.group("p") else "w"
        val = m.group(kind)
        if kind == "q":
            val = re.sub(r"\\(.)", r"\1", val[1:-1])
        out.append((kind, val, m.start(kind)))
        pos = m.end()
    return out


def _field_name(project: Project, word: str) -> str:
    if word == "document" and word in custom_fields(project):
        return f"field.{word}"  # a field of the model named "document" keeps its meaning (saved queries)
    if word.startswith(("field.", "link.")) or word in BUILTIN:
        return word
    if word in custom_fields(project):
        return f"field.{word}"
    raise ValidationFailed(f"Unknown query field '{word}'", {"field": word})


_KEYWORDS = ("AND", "OR", "NOT", "TO")


class _Parser:
    """Recursive descent: or-expression := and-expression (OR and-expression)*;
    and-expression := unary ([AND] unary)*; unary := NOT unary | -clause | ( or-expression ) | clause | word."""

    def __init__(self, project: Project, text: str) -> None:
        if len(text or "") > MAX_QUERY_LENGTH:
            raise ValidationFailed(f"The query is longer than {MAX_QUERY_LENGTH} characters")
        self.project = project
        self.toks = _tokens(text or "")
        self.i = 0
        self.depth = 0  # link conditions inside link conditions
        self.nest = 0   # parentheses, NOT chains and braces inside each other
        self.top_words: list[str] = []

    def enter(self) -> None:
        self.nest += 1
        if self.nest > MAX_NESTING:
            raise ValidationFailed(f"The query is nested too deeply (at most {MAX_NESTING} levels of parentheses, "
                                   f"NOT and braces, at {self.where()})")

    def peek(self, k: int = 0) -> tuple[str, str, int] | None:
        return self.toks[self.i + k] if self.i + k < len(self.toks) else None

    def where(self) -> str:
        t = self.peek()
        return f"position {t[2] + 1}" if t else "the end"

    def expect(self, val: str) -> None:
        t = self.peek()
        if t is None or t[1] != val:
            raise ValidationFailed(f"Expected '{val}' at {self.where()}")
        self.i += 1

    def is_word(self, val: str) -> bool:
        t = self.peek()
        return bool(t and t[0] == "w" and t[1] == val)

    def value(self) -> str:
        t = self.peek()
        if t is None or t[0] == "p" or (t[0] == "w" and t[1] in ("AND", "OR", "NOT")):
            raise ValidationFailed(f"Expected a value at {self.where()}")
        self.i += 1
        return t[1]

    def parse(self) -> tuple[str | None, list[Node]]:
        node = self.or_expr(top=True)
        if self.peek() is not None:
            raise ValidationFailed(f"Unexpected '{self.peek()[1]}' at {self.where()}")
        if node is None:
            nodes: list[Node] = []
        elif isinstance(node, Group) and node.kind == "and" and not node.negate:
            nodes = list(node.children)
        else:
            nodes = [node]
        return (" ".join(self.top_words) or None), nodes

    def or_expr(self, top: bool = False) -> Node | None:
        parts = [self.and_expr(top)]
        while self.is_word("OR"):
            self.i += 1
            parts.append(self.and_expr(False))
        if len(parts) > 1:
            # free words inside an OR branch are text conditions, not the global search
            if any(p is None for p in parts):
                raise ValidationFailed(f"OR needs a condition on both sides (near {self.where()})")
            return Group(any_of=parts)
        return parts[0]

    def and_expr(self, top: bool) -> Node | None:
        parts: list[Node] = []
        start_words = len(self.top_words)
        while True:
            t = self.peek()
            if t is None or (t[0] == "p" and t[1] in (")", "}")) or self.is_word("OR"):
                break
            if self.is_word("AND"):
                self.i += 1
                continue
            n = self.unary(top)
            if n is not None:
                parts.append(n)
        if self.is_word("OR") and top and len(self.top_words) > start_words:
            # "pressure OR drift": the words become text conditions of this branch
            words = self.top_words[start_words:]
            del self.top_words[start_words:]
            parts.append(Condition(field="text", op="contains", values=words))
        if not parts:
            return None
        return parts[0] if len(parts) == 1 else Group(all_of=parts)

    def unary(self, top: bool) -> Node | None:
        t = self.peek()
        kind, val, _pos = t
        if kind == "w" and val == "NOT":
            self.i += 1
            if self.peek() is None:
                raise ValidationFailed("NOT needs a clause after it")
            self.enter()
            n = self.unary(False)
            self.nest -= 1
            if n is None:
                raise ValidationFailed("NOT applies to conditions, e.g. NOT priority:must")
            n.negate = not n.negate
            return n
        if kind == "p" and val == "(":
            self.i += 1
            self.enter()
            n = self.or_expr(False)
            self.nest -= 1
            self.expect(")")
            if n is None:
                raise ValidationFailed("Empty parentheses")
            return n
        if kind == "p":
            raise ValidationFailed(f"Unexpected '{val}' at {self.where()}")
        if kind == "w" and val.startswith("-") and len(val) > 1 and self.peek(1) and self.peek(1)[1] == ":":
            self.toks[self.i] = ("w", val[1:], t[2])
            n = self.clause()
            n.negate = not n.negate
            return n
        nxt = self.peek(1)
        if kind == "w" and nxt and nxt[1] == ":":
            return self.clause()
        self.i += 1
        word = f'"{val}"' if kind == "q" else val
        if top:
            self.top_words.append(word)
            return None
        return Condition(field="text", op="contains", values=[val])

    def far_end(self, written: str, name: str, info: FieldInfo) -> Condition:
        """``link.<type>.<dir>:{ conditions on the far end }`` — the braces hold an ordinary query (AND, OR, NOT,
        groups, further link conditions up to the depth limit)."""
        if info.kind != "link":
            raise ValidationFailed(f"Braces {{…}} belong to link conditions (link.<type>.out or link.<type>.in), "
                                   f"not to '{written}'")
        self.depth += 1
        if self.depth > MAX_LINK_DEPTH:
            raise ValidationFailed(f"Link conditions can be nested at most {MAX_LINK_DEPTH} levels deep "
                                   f"(at {self.where()})")
        self.i += 1  # the opening brace
        self.enter()
        inner = self.or_expr(False)
        self.nest -= 1
        self.expect("}")
        self.depth -= 1
        if inner is None:
            raise ValidationFailed(f"'{written}:{{}}' needs at least one condition between the braces")
        nested = list(inner.children) if isinstance(inner, Group) and inner.kind == "and" and not inner.negate \
            else [inner]
        return Condition(field=name, op="match", match=nested)

    def clause(self) -> Condition:
        _kind, val, _pos = self.peek()
        name = _field_name(self.project, val)
        info = field_info(self.project, name)
        self.i += 2
        t = self.peek()
        if t is None:
            raise ValidationFailed(f"'{val}:' needs a value")
        if t[1] == "{" and t[0] == "p":
            return self.far_end(val, name, info)
        if t[1] == "(":
            self.i += 1
            vals = [self.value()]
            while self.is_word("OR"):
                self.i += 1
                vals.append(self.value())
            self.expect(")")
            return Condition(field=name, op="contains" if info.kind == "text" else "in", values=vals)
        if t[1] == "[":
            self.i += 1
            lo = self.value()
            if not self.is_word("TO"):
                raise ValidationFailed("A range is written [from TO to]")
            self.i += 1
            hi = self.value()
            self.expect("]")
            return Condition(field=name, op="between", values=[None if lo == "*" else lo, None if hi == "*" else hi])
        v = self.value()
        if v == "*":
            return Condition(field=name, op="exists", values=[True])
        if info.kind == "bool":
            return Condition(field=name, op="is", values=[v])
        if info.kind == "link" and v.lower() in ("true", "false"):
            return Condition(field=name, op="exists", values=[v.lower() == "true"])
        if info.kind in ("number", "date"):
            return Condition(field=name, op="between", values=[v, v])
        return Condition(field=name, op="contains" if info.kind == "text" else "in", values=[v])


def parse_query(project: Project, text: str) -> tuple[str | None, list[Node]]:
    """Query language → (free text, conditions incl. or/and groups)."""
    return _Parser(project, text).parse()


_PLAIN = re.compile(r"^[^\s()\[\]{}:\"]+$")


def _fmt_value(v: Any) -> str:
    if v is None:
        return "*"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v)
    return s if _PLAIN.match(s) and s not in _KEYWORDS else '"' + s.replace('"', '\\"') + '"'


def _fmt_condition(c: Condition, custom: dict[str, FieldDef]) -> str | None:
    name = c.field
    if name.startswith("field.") and name[6:] in custom and name[6:] not in BUILTIN:
        name = name[6:]
    neg = "NOT " if c.negate else ""
    if c.op == "match":
        inner = " ".join(x for x in (_fmt_node(n, custom, False) for n in c.match or []) if x)
        return f"{neg}{name}:{{{inner}}}"
    if c.field == "text" and c.op == "contains" and not c.negate and len(c.values) == 1:
        return _fmt_value(c.values[0])  # a plain word
    if c.op == "exists":
        truthy = _bool(c.values or [True])
        if not truthy:
            neg = "" if c.negate else "NOT "
        return f"{neg}{name}:*"
    if c.op == "between":
        lo = c.values[0] if c.values else None
        hi = c.values[1] if len(c.values) > 1 else None
        if lo is not None and lo == hi:
            return f"{neg}{name}:{_fmt_value(lo)}"
        return f"{neg}{name}:[{_fmt_value(lo)} TO {_fmt_value(hi)}]"
    if c.op == "is":
        return f"{neg}{name}:{_fmt_value(_bool(c.values))}"
    vals = [_fmt_value(v) for v in c.values]
    if not vals:
        return None
    return f"{neg}{name}:{vals[0]}" if len(vals) == 1 else f"{neg}{name}:({' OR '.join(vals)})"


def _fmt_node(n: Node, custom: dict[str, FieldDef], nested: bool) -> str | None:
    if isinstance(n, Condition):
        return _fmt_condition(n, custom)
    parts = [x for x in (_fmt_node(c, custom, True) for c in n.children) if x]
    if not parts:
        return None
    inner = (" OR " if n.kind == "or" else " ").join(parts)
    if n.negate:
        return f"NOT ({inner})"
    return f"({inner})" if (nested or n.kind == "or") and len(parts) > 1 else inner


def format_query(project: Project, q: str | None, conditions: list[Node]) -> str:
    """(free text, conditions) → query language."""
    custom = custom_fields(project)
    parts = [x for x in (_fmt_node(c, custom, False) for c in conditions) if x]
    if q:
        parts.append(q)
    return " ".join(parts)
