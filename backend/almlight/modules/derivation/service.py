"""Derivation: evaluate the rules of a project's information model over a scope and apply what a person confirms.

Two steps with one result shape. :func:`build_plan` only reads: it resolves the scope, evaluates every rule and
returns exact proposals (what would be created, updated, reused or left alone, and why). :func:`apply_plan` writes the
plan — through the normal item and link services, so versions, suspect marking, lifecycle rules, audit and
notifications apply as for a person's own edit. A dry run is just the first step: it writes, audits and notifies
nothing.

Identity and provenance of a derived item live in an ``ExternalRef`` of system ``derive``: the rule, the identity
string, the sources (key and version), the hash of the rendered proposal, the version of the derived item at the time
and who confirmed. A re-run compares that record with the item: same hash -> unchanged; source changed and the item
untouched since -> update; item edited by a person since -> conflict (never overwritten); frozen -> reported.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from almlight.core import richtext
from almlight.core.db import utcnow
from almlight.core.errors import Conflict, DomainError, NotFound, ValidationFailed
from almlight.modules.assistant import llm as provider
from almlight.modules.assistant import policy
from almlight.modules.audit import service as audit
from almlight.modules.derivation import llm as derive_llm
from almlight.modules.derivation.model_rules import MODEL_RULE, DerivationModelDef
from almlight.modules.derivation.rules import (
    DerivationRule,
    ItemProposal,
    LinkProposal,
    MissingValue,
    problems_by_rule,
    render,
)
from almlight.modules.identity.models import User
from almlight.modules.integrations.models import ExternalRef
from almlight.modules.items import query as item_query
from almlight.modules.items import service as items_svc
from almlight.modules.items.fields import normalize_fields
from almlight.modules.items.lifecycle import is_frozen, state_def
from almlight.modules.items.models import DEFER_HEAVY, Item, ItemVersion
from almlight.modules.links import service as links_svc
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project

SYSTEM = "derive"
REF_KIND = "item"
MAX_PROPOSALS = 2000  # item proposals of one run
MAX_LINKS = 5000  # link proposals of one run
MAX_SCOPE = 5000
MAX_EXCLUDE = 5000
MAX_EVALUATIONS = 20000  # sources x entries of one run
CHUNK = 5000  # ids per IN list
ACTIONS = ("create", "update", "unchanged", "reuse", "conflict", "frozen", "ambiguous", "skipped")


# --- scope -----------------------------------------------------------------------------------------------------------


@dataclass
class Scope:
    root: str | None = None
    keys: list[str] | None = None
    query: Any = None  # str (query language) or a selection object
    through: str | None = None  # "<link type>" (outgoing) or "<link type>:in"


def _too_wide(count: int) -> None:
    if count > MAX_SCOPE:
        raise ValidationFailed(f"The scope has more than {MAX_SCOPE} items — narrow it down", {"limit": MAX_SCOPE})


def _chunks(ids: list[Any]) -> list[list[Any]]:
    return [ids[n:n + CHUNK] for n in range(0, len(ids), CHUNK)] or [[]]


def _structure_ids(db: Session, project: Project, root: Item) -> list[uuid.UUID]:
    """The root and everything below it along the structural link types, inside the project."""
    structural = project.model.structural_link_types()
    ids: set[uuid.UUID] = {root.id}
    if structural:
        tree = select(Link.target_id.label("id")).where(
            Link.source_id == root.id, Link.type_key.in_(structural), Link.deleted_at.is_(None),
            Link.project_id == project.id).cte(f"derive_tree_{uuid.uuid4().hex[:8]}", recursive=True)
        tree = tree.union(select(Link.target_id).join(tree, Link.source_id == tree.c.id).where(
            Link.type_key.in_(structural), Link.deleted_at.is_(None), Link.project_id == project.id))
        ids |= set(db.execute(select(Item.id).where(Item.id.in_(select(tree.c.id)), Item.project_id == project.id,
                                                     Item.deleted_at.is_(None)).limit(MAX_SCOPE + 1)).scalars())
    return list(ids)


def _step_through(db: Session, project: Project, ids: list[uuid.UUID], through: str) -> list[uuid.UUID]:
    link_key, _, direction = through.partition(":")
    if project.model.link_type(link_key) is None or direction not in ("", "in"):
        raise ValidationFailed(f"Unknown link type '{through}' in the scope (use a link type key, or 'key:in' to "
                               "follow the links backwards)")
    here, there = (Link.source_id, Link.target_id) if direction == "" else (Link.target_id, Link.source_id)
    out: dict[uuid.UUID, None] = {}
    for chunk in _chunks(ids):
        found = select(there).where(here.in_(chunk), Link.type_key == link_key, Link.deleted_at.is_(None),
                                    Link.project_id == project.id)
        for item_id in db.execute(select(Item.id).where(Item.id.in_(found), Item.project_id == project.id,
                                                        Item.deleted_at.is_(None)).limit(MAX_SCOPE + 1)).scalars():
            out[item_id] = None
        _too_wide(len(out))
    return list(out)


def scope_ids(db: Session, project: Project, user: User, scope: Scope) -> list[uuid.UUID]:
    """The items the rules are evaluated for. Everything is looked up inside the project: a root or a key of another
    project is "not found"."""
    given = [x for x in (scope.root, scope.keys, scope.query) if x]
    if len(given) != 1:
        raise ValidationFailed("Give exactly one of root, keys or query as the scope")
    if scope.root:
        ids = _structure_ids(db, project, items_svc.get_item(db, project, scope.root))
        _too_wide(len(ids))  # before an IN list is built from them
    elif scope.keys:
        keys = list(dict.fromkeys(k.strip().upper() for k in scope.keys if k.strip()))
        rows = db.execute(select(Item.id, Item.key).where(Item.project_id == project.id, Item.key.in_(keys),
                                                          Item.deleted_at.is_(None))).all()
        missing = [k for k in keys if k not in {r.key for r in rows}]
        if missing:
            raise NotFound(f"Items not found: {', '.join(missing[:10])}", {"missing": missing})
        ids = [r.id for r in rows]
    else:
        q = scope.query
        if isinstance(q, str):
            free, conditions = item_query.parse_query(project, q)
            iq = items_svc.ItemQuery(q=free, conditions=conditions or None, user_id=user.id, limit=MAX_SCOPE + 1)
        else:
            conditions = item_query.parse_conditions(q.conditions or [])
            free = q.q
            if q.ql:
                text_q, more = item_query.parse_query(project, q.ql)
                free = " ".join(x for x in (free, text_q) if x) or None
                conditions += more
            iq = items_svc.ItemQuery(q=free, types=q.types, conditions=conditions or None, user_id=user.id,
                                     limit=MAX_SCOPE + 1)
        rows_, _total = items_svc.query_items(db, project, iq, max_limit=MAX_SCOPE + 1)
        ids = [i.id for i in rows_]
    _too_wide(len(ids))
    if scope.through:
        ids = _step_through(db, project, ids, scope.through)
    _too_wide(len(ids))
    return ids


# --- rendering -----------------------------------------------------------------------------------------------------


def _field_text(project: Project, item: Item, key: str) -> str | None:
    value = item.fields.get(key)
    if value is None or value == "" or value == []:
        return None
    t = project.model.item_type(item.type_key)
    f = t.field(key) if t else None
    labels = {o.key: o.label for o in f.options} if f is not None else {}
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, list):
        return ", ".join(labels.get(str(v), str(v)) for v in value)
    return labels.get(str(value), str(value))


def _lookup(project: Project, item: Item, slots: dict[str, dict[str, str] | None] | None = None):
    """The value of a placeholder for one source. ``slot.<entry>.<slot>`` is a value a language model wrote (only the
    model proposals have them; a rule cannot use them, its placeholders are checked when the model is saved)."""
    def get(name: str) -> str | None:
        if name == "key":
            return item.key
        if name == "title":
            return item.title
        if name.startswith("slot."):
            entry, _, slot = name[5:].partition(".")
            return ((slots or {}).get(entry) or {}).get(slot)
        return _field_text(project, item, name[6:])

    return get


def _digest(content: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def proposal_id(rule: str, entry: str, identity: str) -> str:
    return hashlib.sha1(f"{rule}|{entry}|{identity}".encode()).hexdigest()[:12]  # noqa: S324 — an id, not a secret


def _end_ref(end: Item | Group) -> str:
    return f"item:{end.key}" if isinstance(end, Item) else f"proposal:{end.id}"


def proposal_digest(g: Group) -> str:
    """What a person confirms by looking at a proposal: the rule, the rendered values, the sources with their versions,
    the item it would change and its links. Independent of what is excluded, so the digest of the preview is the
    digest of the apply as long as nothing it shows has changed."""
    content = {
        "id": g.id, "rule": _digest(g.rule.model_dump(by_alias=True, mode="json")), "action": g.action,
        "hash": g.digest, "origin": [g.origin, g.model_name],
        "sources": sorted((s.key, s.version_no) for s in g.sources),
        "item": [g.item.key, g.item.version_no] if g.item is not None else None,
        "links": sorted([p.entry.link, _end_ref(p.src), _end_ref(p.dst), p.attributes, p.base_action]
                        for p in g.links)}
    return _digest(content)[:16]


def _writes(g: Group) -> bool:
    return (g.action in ("create", "update") or (g.action == "unchanged" and g.new_sources)
            or any(p.action == "create" for p in g.links))


def check_confirmed(plan: Plan, confirmed: dict[str, str]) -> None:
    """An apply is bound to what the person looked at: every proposal that would write something must be in the
    confirmed set with the digest the preview showed. Anything else (a new component under the root, a changed part
    number, an edited rule) was never seen -> 409 and nothing is written."""
    stale = [g.id for g in plan.groups if not g.excluded and _writes(g) and confirmed.get(g.id) != proposal_digest(g)]
    if stale:
        raise Conflict(f"The preview is out of date — {len(stale)} proposal(s) changed since it was made; "
                       "preview again and check them", {"stale": stale[:100], "count": len(stale)})


def external_id(rule: str, identity: str) -> str:
    """The identity as stored in ``external_refs`` (255 characters at most)."""
    ident = f"{rule}:{identity}"
    return ident if len(ident) <= 255 else f"{rule}:#{hashlib.sha1(identity.encode()).hexdigest()}"  # noqa: S324


# --- the plan ----------------------------------------------------------------------------------------------------


@dataclass
class Group:
    """One proposed item: a rule's entry for an identity. Several sources can share it (one function for four parts)."""

    id: str
    rule: DerivationRule
    entry: ItemProposal
    identity: str | None
    title: str = ""
    description: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    fields: dict[str, Any] = field(default_factory=dict)
    digest: str = ""
    sources: list[Item] = field(default_factory=list)
    action: str = "create"
    reason: str | None = None
    item: Item | None = None
    ref: ExternalRef | None = None
    excluded: bool = False
    links: list[LinkPlan] = field(default_factory=list)
    new_sources: bool = False
    key: str | None = None  # the key of the item after an apply
    origin: str = "rule"  # who wrote the proposal: "rule" or "model"
    model_name: str | None = None  # the language model, when origin is "model"

    @property
    def available(self) -> bool:
        """The item exists (or will exist after this run)."""
        return self.item is not None or (self.action == "create" and not self.excluded)


@dataclass
class LinkPlan:
    rule: DerivationRule
    entry: LinkProposal
    src: Item | Group
    dst: Item | Group
    attributes: dict[str, Any] = field(default_factory=dict)
    action: str = "create"  # create | exists | skipped
    reason: str | None = None
    base_action: str = "create"  # the same decision when nothing is excluded (what the preview digest covers)


@dataclass
class Plan:
    rules: list[DerivationRule]
    groups: list[Group]
    links: list[LinkPlan]
    sources: int
    warnings: list[str]
    unknown_excluded: list[str]
    model: ModelSide | None = None


def _end_type(end: Item | Group) -> str:
    return end.type_key if isinstance(end, Item) else end.entry.type


def select_rules(project: Project, keys: list[str] | None) -> tuple[list[DerivationRule], list[str]]:
    """The rules to run and the warnings about those left out. A rule that no longer fits the model (a field or type it
    names was removed) is not run: asked for by name it is refused, otherwise it is skipped with a warning."""
    rules = project.model.derivation_rules
    if not rules:
        raise ValidationFailed("This project's information model has no derivation rules")
    broken = problems_by_rule(rules, project.model)
    if keys:
        unknown = [k for k in keys if k not in {r.key for r in rules}]
        if unknown:
            raise ValidationFailed(f"Unknown derivation rule(s): {', '.join(unknown)}", {"unknown": unknown})
        for k in keys:
            if k in broken:
                raise ValidationFailed(f"The derivation rule '{k}' does not fit this project's model: {broken[k][0]}")
    chosen = [r for r in rules if (not keys or r.key in set(keys)) and r.key not in broken]
    warnings = [f"The derivation rule '{k}' does not fit this project's model and was not run: {m[0]}"
                for k, m in broken.items() if not keys]
    if not chosen:
        raise ValidationFailed("None of the derivation rules fits this project's model")
    return chosen, warnings


def _candidates(db: Session, project: Project, user: User, rule: DerivationRule, ids: list[uuid.UUID]) -> list[Item]:
    if not ids:
        return []
    stmt = select(Item).options(*DEFER_HEAVY).where(Item.project_id == project.id, Item.deleted_at.is_(None),
                                                    Item.id.in_(ids))
    if rule.scope_types:
        stmt = stmt.where(Item.type_key.in_(rule.scope_types))
    if rule.when:
        free, nodes = item_query.parse_query(project, rule.when)
        stmt = item_query.apply_conditions(stmt, item_query.Context(project, user.id, db), nodes)
    return list(db.execute(stmt.order_by(Item.type_key, Item.seq)).scalars())


@dataclass
class ModelSide:
    """A run whose proposals are written by a language model (docs/24): the block of the template, the chosen model and
    where the answers come from — the model itself (a preview) or the answers the preview showed (an apply)."""

    block: DerivationModelDef
    model: provider.Model
    only_unmatched: bool = True
    given: dict[str, Any] | None = None  # the answers of an earlier preview; None = ask the model
    answers: dict[str, dict[str, Any]] = field(default_factory=dict)  # filled by build_plan
    versions: dict[str, int] = field(default_factory=dict)  # item key -> the version the answer belongs to
    asked: int = 0


def model_block_problems(project: Project) -> list[str]:
    from almlight.modules.derivation.model_rules import problems

    block = project.model.derivation_model
    return problems(block, project.model) if block is not None else []


def model_side(project: Project, model_id: str | None, only_unmatched: bool, given: dict[str, Any] | None) -> ModelSide:
    """The model side of a run, or the reason there is none: no block in the model, a block that does not fit it, no
    model that this project may use."""
    block = project.model.derivation_model
    if block is None:
        raise ValidationFailed("This project's information model has no language-model proposals "
                               "(derivation_model)")
    bad = model_block_problems(project)
    if bad:
        raise ValidationFailed(f"The language-model proposals do not fit this project's model: {bad[0]}")
    chosen = policy.require(project, model_id)
    return ModelSide(block=block, model=chosen, only_unmatched=only_unmatched, given=given)


def _model_sources(db: Session, project: Project, user: User, side: ModelSide, rule: DerivationRule,
                   ids: list[uuid.UUID], warnings: list[str]) -> list[Item]:
    """The items the model is asked about: those the block's scope selects, minus those a rule already covers (when
    ``only_unmatched``) and those whose items the model already derived (they are not asked again)."""
    candidates = _candidates(db, project, user, rule, ids)
    if side.only_unmatched:
        covered: set[uuid.UUID] = set()
        broken = problems_by_rule(project.model.derivation_rules, project.model)
        for r in project.model.derivation_rules:
            if r.key not in broken:
                covered |= {i.id for i in _candidates(db, project, user, r, [c.id for c in candidates])}
        candidates = [c for c in candidates if c.id not in covered]
    refs = _derived_refs(db, project, [rule])
    fresh: list[Item] = []
    for c in candidates:
        try:
            wanted = [external_id(rule.key, render(e.identity, _lookup(project, c))) for e in rule.items]
        except MissingValue:
            wanted = []
        if wanted and all(w in refs for w in wanted):
            continue
        fresh.append(c)
    if len(candidates) - len(fresh):
        warnings.append(f"{len(candidates) - len(fresh)} item(s) already have proposals from the model and were not "
                        "asked again")
    if len(fresh) > derive_llm.MAX_MODEL_SOURCES:
        raise ValidationFailed(f"The language model would have to read {len(fresh)} items (at most "
                               f"{derive_llm.MAX_MODEL_SOURCES} per run) — narrow down the scope",
                               {"limit": derive_llm.MAX_MODEL_SOURCES})
    return fresh


def _model_answers(db: Session, project: Project, user: User, side: ModelSide, sources: list[Item]) -> None:
    """Fill ``side.answers``: from the earlier preview's answers (their signature checked, then validated again) or by
    asking the model.

    Asking can take minutes, so the database is let go of first: the questions are built from the items, the request is
    audited in a transaction of its own (committed), and nothing is held while the model thinks. Afterwards the sources
    are looked at again — an item that changed meanwhile has no usable answer."""
    if side.given is not None:
        for item in sources:
            side.versions[item.key] = item.version_no
            raw = side.given.get(item.key)
            if raw is None:
                side.answers[item.key] = {"error": "No answer of the preview for this item"}
                continue
            try:
                answer, seen = derive_llm.verified(project.id, side.model.id, item.key, raw,
                                                   derive_llm.block_digest(side.block))
            except derive_llm.Forged:
                raise ValidationFailed(f"The answer for {item.key} was not written by the language model of this "
                                       "server (its signature is missing or wrong, or the template changed since the "
                                       "preview) — preview again") from None
            if seen != item.version_no:
                raise Conflict(f"{item.key} was changed since the preview — preview again", {"stale": [item.key]})
            side.answers[item.key] = derive_llm.answer_from_request(project, side.block, answer)
        return
    if not sources:
        return
    side.asked = len(sources)
    asked = derive_llm.questions(project, side.block, sources, lambda item, key: _field_text(project, item, key))
    audit.record(db, actor=user, action="derivation.model_asked", entity_type="project", entity_id=project.id,
                 project_id=project.id,
                 summary=f"Asked the language model {side.model.label} about {len(asked)} item(s)",
                 details={"model": side.model.id, "local": side.model.local, "keys": [q.key for q in asked][:200]})
    db.commit()  # the audit entry stands even if the model fails; the connection goes back to the pool
    answers = derive_llm.ask(project, side.block, side.model, asked)
    current = dict(db.execute(select(Item.key, Item.version_no).where(
        Item.project_id == project.id, Item.deleted_at.is_(None), Item.key.in_([q.key for q in asked]))).all())
    for q in asked:
        side.versions[q.key] = q.version_no
        side.answers[q.key] = (answers[q.key] if current.get(q.key) == q.version_no else
                               {"error": "Changed while the model was being asked — preview again"})


def signed_answers(project: Project, side: ModelSide) -> dict[str, dict[str, Any]]:
    """The answers of the run as the preview hands them out: each signed, so an apply can prove they are the model's."""
    block = derive_llm.block_digest(side.block)
    return {key: derive_llm.signed(project.id, side.model.id, key, side.versions[key], answer, block)
            for key, answer in side.answers.items() if key in side.versions}


def _render_entry(project: Project, rule: DerivationRule, entry: ItemProposal, source: Item,
                  slots: dict[str, dict[str, str] | None] | None = None) -> Group | str:
    """The rendered proposal of one entry for one source, or the reason it is skipped."""
    lookup = _lookup(project, source, slots)
    try:
        identity = render(entry.identity, lookup)
        title = " ".join(str(render(entry.title, lookup)).split())
        description = render(entry.description, lookup) if entry.description else None
        raw = {k: render(v, lookup) for k, v in entry.fields.items()}
    except MissingValue as exc:
        return f"No value for {{{exc.name}}} on {source.key}"
    if not title:
        return "The rendered title is empty"
    if len(title) > items_svc.MAX_TITLE:
        return f"The rendered title is longer than {items_svc.MAX_TITLE} characters"
    group = Group(id=proposal_id(rule.key, entry.id, identity), rule=rule, entry=entry, identity=identity, title=title,
                  description=description, raw=raw)
    group.digest = _digest({"type": entry.type, "title": title, "description": description, "fields": raw})
    return group


def _validated(db: Session, project: Project, g: Group, item: Item | None) -> str | None:
    """Check the rendered values as the item would be stored; the reason when they do not fit."""
    t = project.model.item_type(g.entry.type)
    assert t is not None
    try:
        if item is None:
            normalized = normalize_fields(db, t.fields, g.raw, apply_defaults=True)
        else:
            normalized = normalize_fields(db, t.fields, g.raw, base=item.fields)
    except ValidationFailed as exc:
        detail = "; ".join(str(v) for v in (exc.details.get("fields") or {}).values())
        return f"Invalid values: {detail}"
    g.fields = {k: normalized[k] for k in g.raw if k in normalized}
    return None


def _match(db: Session, project: Project, g: Group, cache: dict[tuple[str, str, str], list[Item]]) -> list[Item]:
    m = g.entry.match
    assert m is not None
    value = g.title if m.field == "title" else g.raw.get(m.field)
    if value is None or value == "":
        return []
    ck = (g.entry.type, m.field, str(value))
    if ck not in cache:
        col = Item.title if m.field == "title" else Item.fields[m.field].astext
        cache[ck] = list(db.execute(select(Item).options(*DEFER_HEAVY).where(
            Item.project_id == project.id, Item.type_key == g.entry.type, Item.deleted_at.is_(None),
            col == str(value)).order_by(Item.seq).limit(5)).scalars())
    return cache[ck]


def _decide(db: Session, project: Project, g: Group, refs: dict[str, ExternalRef], items: dict[uuid.UUID, Item],
            cache: dict[tuple[str, str, str], list[Item]], taken: dict[tuple[str, str, str], str]) -> None:
    ref = refs.get(external_id(g.rule.key, g.identity or ""))
    if ref is not None:
        g.ref = ref
        item = items.get(ref.item_id)
        if item is None or item.deleted_at is not None:
            g.action, g.reason = "skipped", f"The derived item {ref.item_id} was deleted — not created again"
            if item is not None:
                g.reason = f"The derived item {item.key} was deleted — not created again"
            return
        g.item = item
        if item.type_key != g.entry.type:
            g.action, g.reason = "skipped", f"The derived item {item.key} is of another type now ({item.type_key})"
            return
        if ref.data.get("hash") == g.digest:
            g.action = "unchanged"
            g.new_sources = _new_sources(g)
            return
        if ref.data.get("version") not in (None, item.version_no):
            g.action = "conflict"
            g.reason = f"{item.key} was changed in Ariadne since it was derived — not overwritten"
            return
        if is_frozen(project, item):
            s = state_def(project, item)
            g.action = "frozen"
            g.reason = f"{item.key} is frozen ({s.label if s else item.state}); revise it to take over the change"
            return
        bad = _validated(db, project, g, item)
        if bad:
            g.action, g.reason = "skipped", bad
            return
        g.action = "update"
        g.new_sources = True
        return
    if g.entry.match is not None:
        found = _match(db, project, g, cache)
        field_ = g.entry.match.field
        value = g.title if field_ == "title" else g.raw.get(field_)
        if len(found) > 1:
            label = project.model.item_type(g.entry.type).label  # type: ignore[union-attr]
            g.action = "ambiguous"
            g.reason = (f"More than one {label} has {field_} '{value}': {', '.join(i.key for i in found[:5])} "
                        "— nothing is guessed")
            return
        if found:
            g.item, g.action = found[0], "reuse"
            g.reason = f"An existing {found[0].key} has the same {field_} and is used as it is"
            return
        ck = (g.entry.type, field_, str(value))
        if ck in taken:
            g.action, g.reason = "ambiguous", (f"Another proposal of this run ({taken[ck]}) has the same {field_} "
                                               f"'{value}'")
            return
        taken[ck] = g.title
    bad = _validated(db, project, g, None)
    if bad:
        g.action, g.reason = "skipped", bad
        return
    g.action = "create"


def _new_sources(g: Group) -> bool:
    known = {s.get("key") for s in (g.ref.data.get("sources") or [])} if g.ref is not None else set()
    return any(s.key not in known for s in g.sources)


def build_plan(db: Session, project: Project, user: User, scope: Scope, rule_keys: list[str] | None,
               exclude: list[str] | None, model: ModelSide | None = None) -> Plan:
    """Evaluate the rules (or the template's language-model block) over the scope. Reads only, with one exception: a
    preview of the model side sends the texts of the source items to the chosen model (which is why it asks only for
    items it needs), audits that, and commits the audit entry before the model is asked."""
    rules, warnings = ([model.block.to_rule()], []) if model is not None else select_rules(project, rule_keys)
    ids = scope_ids(db, project, user, scope)
    groups: dict[tuple[str, str], Group] = {}
    order: list[Group] = []  # every proposal in the order it was found
    pending: list[tuple[DerivationRule, Item, dict[str, Group | Item], list[LinkProposal]]] = []
    seen_sources: set[uuid.UUID] = set()
    evaluations = 0
    for rule in rules:
        candidates = (_model_sources(db, project, user, model, rule, ids, warnings) if model is not None
                      else _candidates(db, project, user, rule, ids))
        if model is not None:
            _model_answers(db, project, user, model, candidates)
        evaluations += len(candidates) * (len(rule.items) + len(rule.links))
        if evaluations > MAX_EVALUATIONS:
            raise ValidationFailed(f"The rules would evaluate more than {MAX_EVALUATIONS} entries (sources x entries)"
                                   " — narrow down the scope or choose fewer rules", {"limit": MAX_EVALUATIONS})
        for source in candidates:
            seen_sources.add(source.id)
            ends: dict[str, Group | Item] = {"source": source}
            answer = model.answers[source.key] if model is not None else None
            slots = answer.get("items") if answer else None
            for entry in rule.items:
                if answer is not None and slots is None:
                    rendered: Group | str = answer.get("error") or "The model gave no usable answer"
                elif slots is not None and slots.get(entry.id) is None:
                    rendered = f"The model proposed nothing for '{entry.id}'"
                else:
                    rendered = _render_entry(project, rule, entry, source, slots)
                if isinstance(rendered, str):
                    label = project.model.item_type(entry.type).label  # type: ignore[union-attr]
                    g = Group(id=proposal_id(rule.key, entry.id, f"src:{source.key}"), rule=rule, entry=entry,
                              identity=None, title=entry.title if "{" not in entry.title else label,
                              action="skipped", reason=rendered, sources=[source])
                    if model is not None:
                        g.origin, g.model_name = "model", model.model.label
                    order.append(g)
                    ends[entry.id] = g
                    continue
                if model is not None:
                    rendered.origin, rendered.model_name = "model", model.model.label
                gk = (rule.key, rendered.identity or "")
                known = groups.get(gk)
                if known is None:
                    groups[gk] = rendered
                    order.append(rendered)
                    known = rendered
                elif known.entry.id != entry.id:
                    rendered.action, rendered.reason = "skipped", (f"The identity {rendered.identity} is also used "
                                                                  f"by the entry '{known.entry.id}' of the rule")
                    order.append(rendered)
                    ends[entry.id] = rendered
                    continue
                elif known.digest != rendered.digest:
                    warnings.append(f"{rule.key}: {source.key} renders '{entry.id}' differently from the first "
                                    f"source of {known.identity} — the first rendering is used")
                if source.id not in {s.id for s in known.sources}:
                    known.sources.append(source)
                ends[entry.id] = known
            pending.append((rule, source, ends, rule.links))
            if len(order) > MAX_PROPOSALS:
                raise ValidationFailed(f"The rules would produce more than {MAX_PROPOSALS} proposals — narrow down "
                                       "the scope or choose fewer rules", {"limit": MAX_PROPOSALS})
    refs = _derived_refs(db, project, rules)
    items: dict[uuid.UUID, Item] = {}
    for chunk in _chunks(list({r.item_id for r in refs.values()})) if refs else []:
        items.update({i.id: i for i in db.execute(select(Item).options(*DEFER_HEAVY).where(
            Item.project_id == project.id, Item.id.in_(chunk))).scalars()})
    cache: dict[tuple[str, str, str], list[Item]] = {}
    taken: dict[tuple[str, str, str], str] = {}
    for g in order:
        if g.action != "skipped":
            _decide(db, project, g, refs, items, cache, taken)
    exclude_set = set(exclude or [])
    for g in order:
        g.excluded = g.id in exclude_set
    unknown = sorted(exclude_set - {g.id for g in order})
    links = _plan_links(db, project, pending)
    return Plan(rules=rules, groups=order, links=links, sources=len(seen_sources), warnings=warnings,
                unknown_excluded=unknown, model=model)


def _derived_refs(db: Session, project: Project, rules: list[DerivationRule]) -> dict[str, ExternalRef]:
    from sqlalchemy import or_

    stmt = select(ExternalRef).where(ExternalRef.project_id == project.id, ExternalRef.system == SYSTEM,
                                     or_(*[ExternalRef.external_id.startswith(f"{r.key}:", autoescape=True)
                                           for r in rules]))
    return {r.external_id: r for r in db.execute(stmt).scalars()}


def _plan_links(db: Session, project: Project, pending: list[tuple[DerivationRule, Item, dict[str, Group | Item],
                                                                  list[LinkProposal]]]) -> list[LinkPlan]:
    plans: list[LinkPlan] = []
    seen: set[tuple[str, int, int]] = set()
    for rule, source, ends, entries in pending:
        for entry in entries:
            src, dst = ends[entry.from_], ends[entry.to]
            sig = (entry.link, id(src), id(dst))
            if sig in seen:
                continue
            seen.add(sig)
            plan = LinkPlan(rule=rule, entry=entry, src=src, dst=dst)
            if len(plans) >= MAX_LINKS:
                raise ValidationFailed(f"The rules would produce more than {MAX_LINKS} links — narrow down the scope "
                                       "or choose fewer rules", {"limit": MAX_LINKS})
            try:
                plan.attributes = {k: render(v, _lookup(project, source)) for k, v in entry.attributes.items()}
            except MissingValue as exc:
                plan.action, plan.reason = "skipped", f"No value for {{{exc.name}}} on {source.key}"
            plans.append(plan)
            home = dst if isinstance(dst, Group) else src if isinstance(src, Group) else None
            if home is not None:
                home.links.append(plan)
    existing = _existing_links(db, project, plans)
    for plan in plans:
        if plan.action != "skipped":
            _decide_link(db, project, plan, existing, ignore_exclusion=True)
            plan.base_action = plan.action
            plan.action, plan.reason = "create", None
            _decide_link(db, project, plan, existing)
        else:
            plan.base_action = "skipped"
    return plans


def _existing_links(db: Session, project: Project, plans: list[LinkPlan]) -> set[tuple[str, uuid.UUID, uuid.UUID]]:
    wanted: dict[str, set[uuid.UUID]] = {}
    for p in plans:
        a = p.src if isinstance(p.src, Item) else p.src.item
        b = p.dst if isinstance(p.dst, Item) else p.dst.item
        if a is not None and b is not None:
            wanted.setdefault(p.entry.link, set()).add(a.id)
    out: set[tuple[str, uuid.UUID, uuid.UUID]] = set()
    for type_key, sources in wanted.items():
        for chunk in _chunks(list(sources)):
            rows = db.execute(select(Link.source_id, Link.target_id).where(
                Link.project_id == project.id, Link.type_key == type_key, Link.source_id.in_(chunk),
                Link.deleted_at.is_(None))).all()
            out |= {(type_key, r.source_id, r.target_id) for r in rows}
    return out


def _decide_link(db: Session, project: Project, p: LinkPlan, existing: set[tuple[str, uuid.UUID, uuid.UUID]],
                 ignore_exclusion: bool = False) -> None:
    """Decide a link before anything is written, so that applying it needs no safety net of its own: the checks
    ``create_link`` makes (allowed endpoints, frozen source, duplicate, own end, attribute values) are made here."""
    lt = project.model.link_type(p.entry.link)
    assert lt is not None
    for end in (p.src, p.dst):
        if isinstance(end, Group):
            if end.excluded and not ignore_exclusion:
                p.action, p.reason = "skipped", f"{end.title or end.entry.id} is excluded"
                return
            if end.item is None and end.action != "create":
                p.action, p.reason = "skipped", f"The proposal '{end.title}' is not applied ({end.action})"
                return
    if not lt.allows(_end_type(p.src), _end_type(p.dst)):
        p.action, p.reason = "skipped", (f"Link type '{lt.label}' does not allow {_end_type(p.src)} -> "
                                         f"{_end_type(p.dst)}")
        return
    a = p.src if isinstance(p.src, Item) else p.src.item
    b = p.dst if isinstance(p.dst, Item) else p.dst.item
    if a is not None and b is not None and a.id == b.id:
        p.action, p.reason = "skipped", f"{a.key} cannot be linked to itself"
        return
    if a is not None and b is not None and (p.entry.link, a.id, b.id) in existing:
        p.action = "exists"
        return
    if a is not None and not lt.editable_on_frozen_source and is_frozen(project, a):
        p.action, p.reason = "skipped", (f"{a.key} is frozen — links of type '{lt.label}' belong to it and cannot "
                                         "change now")
        return
    try:
        normalize_fields(db, lt.attributes, p.attributes, apply_defaults=True, what="link attribute")
    except ValidationFailed as exc:
        detail = "; ".join(str(v) for v in (exc.details.get("fields") or {}).values())
        p.action, p.reason = "skipped", f"Invalid values: {detail}"
        return
    p.action = "create"


# --- apply ---------------------------------------------------------------------------------------------------------


def _sources_data(g: Group) -> list[dict[str, Any]]:
    return [{"key": s.key, "version": s.version_label, "version_no": s.version_no} for s in g.sources]


def _ref_data(g: Group, item: Item, actor: User, mode: str, previous: dict[str, Any] | None) -> dict[str, Any]:
    sources = {s["key"]: s for s in (previous or {}).get("sources", [])}
    sources.update({s["key"]: s for s in _sources_data(g)})
    return {"rule": g.rule.key, "rule_label": g.rule.label, "entry": g.entry.id, "identity": g.identity,
            "hash": g.digest, "version": item.version_no, "version_label": item.version_label,
            "sources": list(sources.values()), "mode": mode, "source": g.origin, "model": g.model_name,
            "confirmed_by": actor.username, "confirmed_by_id": str(actor.id), "confirmed_at": utcnow().isoformat()}


def _note(g: Group) -> str:
    keys = ", ".join(s.key for s in g.sources[:6]) + (" …" if len(g.sources) > 6 else "")
    if g.origin == "model":
        return f"Suggested by the language model {g.model_name} for {keys}"
    return f"Derived by rule '{g.rule.key}' ({g.rule.label}) from {keys}"


def apply_plan(db: Session, project: Project, actor: User, plan: Plan, scope: Scope) -> dict[str, Any]:
    """Write the plan. Items first, then links; one transaction part (a savepoint): an error leaves nothing behind."""
    counts = {"created": 0, "updated": 0, "links": 0, "records": 0}
    errors: list[str] = []
    warnings: list[str] = []
    created: list[str] = []
    updated: list[str] = []
    made: set[tuple[str, uuid.UUID, uuid.UUID]] = set()
    savepoint = db.begin_nested()
    try:
        for g in plan.groups:
            if g.excluded:
                continue
            try:
                _apply_group(db, project, actor, g, counts, created, updated)
            except DomainError as exc:
                errors.append(f"{g.title or g.entry.id}: {exc.message}")
        if not errors:
            for p in plan.links:
                if p.action != "create":
                    continue
                a = p.src if isinstance(p.src, Item) else p.src.item
                b = p.dst if isinstance(p.dst, Item) else p.dst.item
                if a is None or b is None:
                    p.action, p.reason = "skipped", "An end of the link was not created"
                    continue
                if (p.entry.link, a.id, b.id) in made:
                    p.action, p.reason = "exists", None
                    continue
                try:  # every check of create_link was made in the plan; what is left raises before anything is written
                    links_svc.create_link(db, project, actor, type_key=p.entry.link, source=a, target=b,
                                          attributes=p.attributes)
                    made.add((p.entry.link, a.id, b.id))
                    counts["links"] += 1
                except DomainError as exc:
                    p.action, p.reason = "skipped", exc.message
                    warnings.append(f"{a.key} -> {b.key} ({p.entry.link}) not linked: {exc.message}")
        if errors:
            savepoint.rollback()
            return {"applied": False, "counts": counts, "errors": errors, "warnings": warnings}
        if any(counts.values()):  # a re-run that finds everything in place leaves no trace (a record is a trace)
            audit.record(db, actor=actor, action="derivation.applied", entity_type="project", entity_id=project.id,
                         project_id=project.id,
                         summary=(f"Derived {counts['created']} item(s), updated {counts['updated']}, linked "
                                  f"{counts['links']} suggested by the language model {plan.model.model.label}"
                                  if plan.model is not None else
                                  f"Derived {counts['created']} item(s), updated {counts['updated']}, linked "
                                  f"{counts['links']} using the rules {', '.join(r.key for r in plan.rules)}"),
                         details={"rules": [r.key for r in plan.rules if r.key != MODEL_RULE], "counts": counts,
                                  "source": "model" if plan.model is not None else "rule",
                                  "model": plan.model.model.id if plan.model is not None else None,
                                  "excluded": sum(1 for g in plan.groups if g.excluded), "created": created[:200],
                                  "updated": updated[:200],
                                  "scope": {"root": scope.root, "keys": scope.keys[:50] if scope.keys else None,
                                            "through": scope.through, "query": scope.query is not None}})
        savepoint.commit()
    except Exception:
        savepoint.rollback()
        raise
    return {"applied": True, "counts": counts, "errors": errors, "warnings": warnings}


def _apply_group(db: Session, project: Project, actor: User, g: Group, counts: dict[str, int], created: list[str],
                 updated: list[str]) -> None:
    if g.action == "create":
        item = items_svc.create_item(db, project, actor, type_key=g.entry.type, title=g.title,
                                     description=richtext.plain_to_html(g.description) if g.description else "",
                                     fields=g.raw, kind="derive", change_note=_note(g))
        g.item, g.key = item, item.key
        _write_ref(db, project, actor, g, item, "created")
        counts["created"] += 1
        created.append(item.key)
    elif g.action == "update":
        assert g.item is not None
        item = g.item
        before = item.version_no  # the version the plan was made for: a person's edit since then wins (a conflict)
        items_svc.update_item(db, project, actor, item, items_svc.ContentChange(
            title=g.title, description=richtext.plain_to_html(g.description) if g.description else None,
            fields=g.raw), expected_version=before, change_note=_note(g))
        if item.version_no != before:
            db.execute(ItemVersion.__table__.update().where(ItemVersion.id == item.head_version_id)
                       .values(kind="derive"))
            counts["updated"] += 1
            updated.append(item.key)
        g.key = item.key
        _write_ref(db, project, actor, g, item, "created")
    elif g.action == "unchanged" and g.new_sources and g.ref is not None and g.item is not None:
        g.key = g.item.key
        merged = {s["key"]: s for s in [*g.ref.data.get("sources", []), *_sources_data(g)]}
        g.ref.data = {**g.ref.data, "sources": list(merged.values())}
        g.ref.updated_at = utcnow()
        counts["records"] += 1
    elif g.item is not None:
        g.key = g.item.key


def _write_ref(db: Session, project: Project, actor: User, g: Group, item: Item, mode: str) -> None:
    ext = external_id(g.rule.key, g.identity or "")
    ref = g.ref or db.execute(select(ExternalRef).where(
        ExternalRef.item_id == item.id, ExternalRef.system == SYSTEM, ExternalRef.kind == REF_KIND,
        ExternalRef.external_id == ext)).scalar_one_or_none()
    if ref is None:
        db.add(ExternalRef(project_id=project.id, item_id=item.id, system=SYSTEM, kind=REF_KIND, external_id=ext,
                           title=item.title[:500], status="derived", data=_ref_data(g, item, actor, mode, None),
                           created_by=actor.id))
    else:
        ref.data = _ref_data(g, item, actor, mode, ref.data)
        ref.title, ref.updated_at = item.title[:500], utcnow()
    db.flush()


def lock_project(db: Session, project: Project) -> None:
    """Applies of one project run one after the other (two simultaneous runs would both create the same items)."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"derive:{project.id}"})


# --- output --------------------------------------------------------------------------------------------------------


def _end_out(end: Item | Group) -> dict[str, Any]:
    if isinstance(end, Item):
        return {"key": end.key, "title": end.title, "proposal": None}
    return {"key": end.item.key if end.item else None, "title": end.title or end.entry.id, "proposal": end.id}


def proposal_out(project: Project, g: Group, locale_tr) -> dict[str, Any]:  # noqa: ANN001
    t = project.model.item_type(g.entry.type)
    return {
        "id": g.id, "rule": g.rule.key, "rule_label": g.rule.label, "entry": g.entry.id, "source": g.origin,
        "model": g.model_name, "action": g.action, "excluded": g.excluded, "type": g.entry.type,
        "type_label": t.label if t else g.entry.type, "title": g.title, "description": g.description,
        "identity": g.identity, "fields": g.fields or g.raw, "key": g.key or (g.item.key if g.item else None),
        "digest": proposal_digest(g), "reason": locale_tr(g.reason),
        "sources": [{"key": s.key, "title": s.title, "version": s.version_label} for s in g.sources],
        "links": [{"type": p.entry.link, "type_label": (project.model.link_type(p.entry.link).label  # type: ignore
                                                        if project.model.link_type(p.entry.link) else p.entry.link),
                   "from": _end_out(p.src), "to": _end_out(p.dst), "action": p.action,
                   "reason": locale_tr(p.reason)} for p in g.links],
    }


def summary(plan: Plan) -> dict[str, int]:
    out = {"rules": len(plan.rules), "sources": plan.sources, "proposals": len(plan.groups),
           **{a: 0 for a in ACTIONS}, "excluded": 0, "links_create": 0, "links_exists": 0, "links_skipped": 0}
    for g in plan.groups:
        if g.excluded:
            out["excluded"] += 1
        else:
            out[g.action] += 1
    for p in plan.links:
        out[f"links_{p.action}"] += 1
    return out
