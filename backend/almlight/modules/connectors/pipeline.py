"""Import pipeline of the connectors: analyse a source model, map it, and create or update items and links.

Rules (same as the ReqIF import): every object keeps its source id as an external reference; a re-import updates
the item with a new version only when the source changed. When the item was also edited in Ariadne since the last
import, the source is *not* applied (reported as a conflict). Frozen items are reported, not changed. A dry run
executes everything inside a savepoint and rolls it back, so the preview is exact.

An object that is new to the pipeline is first compared with what the project already has (``find_matches``): when
its human id (a requirement id) leads to exactly one item of the mapped type, that item is linked instead of a
second one being created. The preview lists every such match; ambiguous or conflicting candidates are reported
and never linked.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core import richtext
from almlight.core.errors import DomainError, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.connectors.base import ExtModel, ExtObject, Suggestion, norm
from almlight.modules.identity.models import User
from almlight.modules.integrations.models import ExternalRef
from almlight.modules.io.reqif_import import _field_value
from almlight.modules.items import service as items_svc
from almlight.modules.items.lifecycle import is_frozen, state_def
from almlight.modules.items.models import Item
from almlight.modules.links import service as links_svc
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project

LABELS = {"ea": "Enterprise Architect", "medini": "medini analyze", "sysml": "SysML v2", "simulink": "Simulink"}


def _target_fields(project: Project, type_key: str) -> dict[str, str]:
    t = project.model.item_type(type_key)
    out: dict[str, str] = {}
    for f in t.fields if t else []:
        if f.computed:
            continue
        out[norm(f.label)] = f.key
        out[norm(f.key)] = f.key
    return out


def analyse(project: Project, model: ExtModel, suggestion: Suggestion, mapping: dict[str, Any]) -> dict[str, Any]:
    """Per source kind: count, suggested and chosen item type, attribute -> field plan; per relation kind likewise."""
    kinds = Counter(o.kind for o in model.objects)
    types_map = mapping.get("types") or {}
    rel_map = mapping.get("relations") or {}
    types = []
    for kind, count in sorted(kinds.items(), key=lambda x: (-x[1], x[0])):
        suggested = suggestion.types.get(kind)
        if suggested and project.model.item_type(suggested) is None:
            suggested = None
        chosen = types_map.get(kind, suggested)
        if chosen == "skip":
            chosen = None
        if chosen and project.model.item_type(chosen) is None:
            raise ValidationFailed(f"Unknown item type '{chosen}' for '{kind}'")
        attrs = sorted({a for o in model.objects if o.kind == kind for a in o.fields})
        fields = _target_fields(project, chosen) if chosen else {}
        sample = next((o.name for o in model.objects if o.kind == kind), "")
        types.append({"kind": kind, "count": count, "suggested": suggested, "mapped": chosen, "sample": sample[:80],
                      "attributes": {a: fields.get(norm(a)) for a in attrs}})
    rels = Counter(r.kind for r in model.relations)
    relations = []
    for kind, count in sorted(rels.items(), key=lambda x: (-x[1], x[0])):
        suggested = suggestion.relations.get(kind)
        if suggested and project.model.link_type(suggested.split(":")[0]) is None:
            suggested = None
        chosen = rel_map.get(kind, suggested)
        if chosen == "skip":
            chosen = None
        if chosen and project.model.link_type(chosen.split(":")[0]) is None:
            raise ValidationFailed(f"Unknown link type '{chosen}' for '{kind}'")
        relations.append({"kind": kind, "count": count, "suggested": suggested, "mapped": chosen})
    return {"types": types, "relations": relations, "objects": len(model.objects), "packages": model.packages}


def run_import(db: Session, project: Project, actor: User, model: ExtModel, suggestion: Suggestion, *,
               mapping: dict[str, Any] | None = None, dry_run: bool = True,
               own_id: Callable[[uuid.UUID], str] | None = None, protected: frozenset[str] = frozenset(),
               finish: Callable[[dict[str, Item], dict[str, int], list[str], set[uuid.UUID]], None] | None = None,
               ) -> dict[str, Any]:
    """Map and import ``model``. Items in a ``protected`` workflow state are neither updated nor given new links
    (reported instead). ``finish`` runs inside the same savepoint after the links — with the imported items by
    source id, the counters, the warnings and the ids of the protected items — so its changes are part of the
    preview and of the rollback."""
    mapping = mapping or {}
    analysis = analyse(project, model, suggestion, mapping)
    type_of = {t["kind"]: t["mapped"] for t in analysis["types"]}
    rel_of = {r["kind"]: r["mapped"] for r in analysis["relations"]}
    label = LABELS.get(model.system, model.system)
    note = f"{label} import ({model.source})"

    existing: dict[str, tuple[uuid.UUID, ExternalRef | None]] = {}
    if own_id is not None:  # elements exported by this installation map back to their items
        ids = select(Item.id).where(Item.project_id == project.id, Item.deleted_at.is_(None))
        for iid in db.execute(ids).scalars():
            existing[own_id(iid)] = (iid, None)
    for ref in db.execute(select(ExternalRef).where(ExternalRef.project_id == project.id,
                                                    ExternalRef.system == model.system,
                                                    ExternalRef.kind == "element")).scalars():
        existing[ref.external_id] = (ref.item_id, ref)
    doc = _document(db, project, mapping.get("document"))
    matches, match_report, match_warnings = find_matches(db, project, model, type_of,
                                                         existing, match_sources(mapping.get("match")),
                                                         match_differing(mapping.get("match")))

    actions = {"created": 0, "updated": 0, "unchanged": 0, "conflicts": 0, "frozen": 0, "skipped": 0, "links": 0,
               "matched": 0}
    if protected:
        actions["protected"] = 0
    warnings: list[str] = [*model.warnings, *match_warnings]
    errors: list[str] = []
    item_of: dict[str, Item] = {}
    protected_ids: set[uuid.UUID] = set()
    savepoint = db.begin_nested()
    try:
        for obj in model.objects:
            type_key = type_of.get(obj.kind)
            if not type_key:
                actions["skipped"] += 1
                continue
            try:
                if (match := matches.get(obj.ext_id)) is not None:
                    item = _adopt(db, project, actor, match, model.system, actions, warnings)
                    if item.state in protected:
                        protected_ids.add(item.id)  # linked to its element, but keeps its links as they are
                else:
                    item = _upsert(db, project, actor, obj, type_key, existing.get(obj.ext_id), model.system, note,
                                   actions, warnings, doc, protected, protected_ids)
                if item is not None:
                    item_of[obj.ext_id] = item
            except DomainError as exc:
                errors.append(f"{obj.name[:60]} ({obj.kind}): {exc.message}")
        keys: dict[str, Item] = {}
        for rel in model.relations:
            link = rel_of.get(rel.kind)
            if not link:
                continue
            link_type, _, direction = link.partition(":")
            s, t = _end(db, project, rel.source, item_of, existing, keys), _end(db, project, rel.target, item_of,
                                                                                   existing, keys)
            if s is None or t is None:
                continue
            if direction == "reverse":
                s, t = t, s
            if s.id in protected_ids:
                continue  # a protected item keeps its links as they are
            if s.id == t.id or db.execute(select(Link.id).where(Link.type_key == link_type, Link.source_id == s.id,
                                                                 Link.target_id == t.id,
                                                                 Link.deleted_at.is_(None))).scalar():
                continue
            try:
                links_svc.create_link(db, project, actor, type_key=link_type, source=s, target=t)
                actions["links"] += 1
            except DomainError as exc:
                warnings.append(f"{rel.kind} {s.key} → {t.key} not imported: {exc.message}")
        if finish is not None:
            finish(item_of, actions, warnings, protected_ids)
        applied = not dry_run and not errors
        if applied:
            audit.record(db, actor=actor, action="connector.imported", entity_type="project", entity_id=project.id,
                         project_id=project.id,
                         summary=f"{label} import of {model.source}: {actions['created']} created, "
                                 f"{actions['updated']} updated, {actions['links']} links",
                         details={"system": model.system, "actions": actions, "warnings": warnings[:100]})
            savepoint.commit()
        else:
            savepoint.rollback()
    except Exception:
        savepoint.rollback()
        raise
    return {"dry_run": dry_run, "applied": applied, "system": model.system, "source": model.source,
            "analysis": analysis, "summary": actions, "matches": match_report[:500], "warnings": warnings[:300],
            "errors": errors[:300]}


# --- recognising items that already exist --------------------------------------------------------------------

# Where an existing item can show the id of a source element, strongest first:
#   id_field     the item's own field that the connector's ``id`` attribute maps to (the project's requirement id)
#   reqif        the ReqIF identifier the ReqIF import stored as external reference (system reqif, spec_object)
#   reqif_ident  the title of that reference: the ReqIF "ID" attribute, or the long name when the file had none
#   key          the item key (SYS-12)
# Only the first two are on by default. The other two can collide with a customer's own numbering or naming, so
# someone has to switch them on after reading the preview.
MATCH_SOURCES = ("id_field", "reqif", "reqif_ident", "key")
MATCH_DEFAULT = ("id_field", "reqif")
MATCH_USAGE = 'match must be "off" or {"by": ["id_field", "reqif", "reqif_ident", "key"], "differing": true}'


@dataclass
class Match:
    obj: ExtObject
    item: Item
    by: str


def match_sources(spec: Any) -> tuple[str, ...]:
    """What the mapping says about recognising existing items: absent = the defaults, ``"off"`` = never,
    ``{"by": [...]}`` = exactly these sources (``MATCH_SOURCES``)."""
    if spec is None or spec is True:
        return MATCH_DEFAULT
    if spec is False or spec == "off":
        return ()
    by = spec.get("by", list(MATCH_DEFAULT)) if isinstance(spec, dict) else None
    if (not isinstance(by, list) or not all(isinstance(b, str) for b in by)
            or set(spec) - {"by", "differing"} or not isinstance(spec.get("differing", False), bool)):
        raise ValidationFailed(MATCH_USAGE)
    for b in by:
        if b not in MATCH_SOURCES:
            raise ValidationFailed(f"Unknown match source '{b}'")
    return tuple(b for b in MATCH_SOURCES if b in by)


def match_differing(spec: Any) -> bool:
    """``{"differing": true}``: link a matching item although its text is not the same as the source's. Off unless
    asked for: an id alone (short names are only unique inside a namespace) is not enough to take an item over."""
    return isinstance(spec, dict) and spec.get("differing") is True


def _chunks(values: list[str], n: int = 500) -> list[list[str]]:
    return [values[i:i + n] for i in range(0, len(values), n)]


def find_matches(db: Session, project: Project, model: ExtModel, type_of: dict[str, str | None],
                 existing: dict[str, tuple[uuid.UUID, ExternalRef | None]], sources: tuple[str, ...],
                 differing: bool = False) -> tuple[dict[str, Match], list[dict[str, Any]], list[str]]:
    """Which not yet imported objects are the item the project already has — never a guess.

    An object is matched when its source id (``match_id``) leads to exactly one live item through the chosen
    sources, that item has the type the object is mapped to, its text is the same as the object's (unless
    ``differing`` is asked for), no other element of this source is linked to it, and no other object of this import
    leads to it either. Everything else stays unmatched (and is reported when a candidate existed), so an unrelated
    item is never taken over. Nothing is written here; the caller links the
    matches inside the import, so a preview shows them and rolls them back.
    """
    label = LABELS.get(model.system, model.system)
    warnings: list[str] = []
    wanted: dict[str, list[ExtObject]] = {}
    for obj in model.objects:
        if obj.match_id and type_of.get(obj.kind) and obj.ext_id not in existing:
            wanted.setdefault(obj.match_id, []).append(obj)
    if not sources or not wanted:
        return {}, [], warnings
    found: dict[str, dict[uuid.UUID, tuple[Item, set[str]]]] = {i: {} for i in wanted}

    def add(match_id: str, item: Item, by: str) -> None:
        found[match_id].setdefault(item.id, (item, set()))[1].add(by)

    live = (Item.project_id == project.id, Item.deleted_at.is_(None))
    ids = sorted(wanted)
    for chunk in _chunks(ids):
        if "key" in sources:
            for item in db.execute(select(Item).where(*live, Item.key.in_(chunk))).scalars():
                add(item.key, item, "key")
        for source, column in (("reqif", ExternalRef.external_id), ("reqif_ident", ExternalRef.title)):
            if source in sources:
                rows = db.execute(select(Item, column).join(ExternalRef, ExternalRef.item_id == Item.id)
                                  .where(*live, ExternalRef.system == "reqif", ExternalRef.kind == "spec_object",
                                         column.in_(chunk)))
                for item, value in rows:
                    add(value, item, source)
    if "id_field" in sources:
        id_field_of = {t: _target_fields(project, t).get(norm("id")) for t in {t for t in type_of.values() if t}}
        by_type: dict[tuple[str, str], list[str]] = {}
        for match_id, objs in wanted.items():
            for obj in objs:
                type_key = type_of[obj.kind]
                if type_key and (field_key := id_field_of.get(type_key)):
                    by_type.setdefault((type_key, field_key), []).append(match_id)
        for (type_key, field_key), values in by_type.items():
            for chunk in _chunks(sorted(set(values))):
                value = Item.fields[field_key].astext
                for item, val in db.execute(select(Item, value).where(*live, Item.type_key == type_key,
                                                                      value.in_(chunk))):
                    add(val, item, "id_field")
    linked = {iid for iid, ref in existing.values() if ref is not None}  # items that are some element already
    claims: dict[uuid.UUID, list[Match]] = {}
    for match_id, candidates in found.items():
        objs = wanted[match_id]
        if not candidates:
            continue
        if len(objs) > 1:
            warnings.append(f"{match_id} is the id of {len(objs)} elements of {label}; not matched to an existing item")
            continue
        obj = objs[0]
        wanted_type = type_of[obj.kind]
        # only items of the mapped type count: a stale reference on an item of another type is no competitor
        fitting = {iid: c for iid, c in candidates.items() if c[0].type_key == wanted_type}
        for other, _ in (c for iid, c in candidates.items() if iid not in fitting):
            warnings.append(f"{match_id} fits {other.key}, but that is a {other.type_key} and {obj.kind} is mapped to "
                            f"{wanted_type}; not matched")
        if not fitting:
            continue
        if len(fitting) > 1:
            keys = ", ".join(sorted(item.key for item, _ in fitting.values()))
            warnings.append(f"{match_id} fits several items ({keys}); not matched")
            continue
        item, by = next(iter(fitting.values()))
        if item.id in linked:
            warnings.append(f"{match_id} fits {item.key}, which is already linked to another element of {label}; "
                            "not matched")
        elif not differing and _differs(item, obj):
            warnings.append(f"{match_id} fits {item.key}, but its text is not the same as in {label}; not linked "
                            "unless you choose to link items whose text differs")
        else:
            claims.setdefault(item.id, []).append(Match(obj, item, "+".join(s for s in MATCH_SOURCES if s in by)))
    matches: dict[str, Match] = {}
    report: list[dict[str, Any]] = []
    for contenders in claims.values():
        if len(contenders) > 1:
            ids_ = ", ".join(sorted(c.obj.match_id or "" for c in contenders))
            warnings.append(f"{contenders[0].item.key} fits several ids of {label} ({ids_}); not matched")
            continue
        m = contenders[0]
        matches[m.obj.ext_id] = m
    for obj in model.objects:  # report in the order of the source
        if (m := matches.get(obj.ext_id)) is not None:
            report.append({"element": obj.ext_id, "name": obj.name[:200], "id": obj.match_id, "item": m.item.key,
                           "title": m.item.title[:200], "by": m.by, "differs": _differs(m.item, obj)})
    return matches, report, warnings


def _adopt(db: Session, project: Project, actor: User, match: Match, system: str, actions: dict[str, int],
           warnings: list[str]) -> Item:
    """Link an item the project already has to its element — the item itself is not changed.

    Nothing says which side is right when the two texts differ, so the item keeps its text (the preview names it).
    From the link on the usual rules apply: a later change in the source updates the item when nobody edited it
    meanwhile, and is reported as a conflict when somebody did.
    """
    item, obj = match.item, match.obj
    if _differs(item, obj):
        warnings.append(f"{item.key} was matched with {obj.match_id} by {match.by}, but its text differs from the "
                        "source; the item is kept as it is")
    _remember(db, project, actor, item, system, obj,
              {"kind": obj.kind, "hash": obj.digest(), "path": " / ".join(obj.path), "version": item.version_no,
               "matched_by": match.by, "matched_id": obj.match_id}, None)
    actions["matched"] += 1
    return item


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _differs(item: Item, obj: ExtObject) -> bool:
    """True unless item and source have the same, non-empty text (whitespace and markup ignored). An id that no
    text confirms is a weaker reason to link than one that does, so it is not acted on by itself."""
    if not (obj.text or "").strip():
        return True
    theirs = _plain(richtext.to_text(richtext.canonical(obj.text) if obj.html else richtext.plain_to_html(obj.text)))
    return not theirs or theirs != _plain(richtext.to_text(item.description or ""))


def _document(db: Session, project: Project, spec: Any) -> Item | None:
    if not spec:
        return None
    return items_svc.get_item(db, project, str(spec))


def _end(db: Session, project: Project, ref: str, item_of: dict[str, Item],
         existing: dict[str, tuple[uuid.UUID, ExternalRef | None]], keys: dict[str, Item]) -> Item | None:
    if ref.startswith("key:"):
        key = ref[4:].upper()
        if key not in keys:
            found = db.execute(select(Item).where(Item.project_id == project.id, Item.key == key,
                                                  Item.deleted_at.is_(None))).scalar_one_or_none()
            if found is None:
                return None
            keys[key] = found
        return keys[key]
    if ref in item_of:
        return item_of[ref]
    if ref in existing:
        item = db.get(Item, existing[ref][0])
        return item if item is not None and item.deleted_at is None else None
    return None


def _upsert(db: Session, project: Project, actor: User, obj: ExtObject, type_key: str,
            known: tuple[uuid.UUID, ExternalRef | None] | None, system: str, note: str, actions: dict[str, int],
            warnings: list[str], doc: Item | None, protected: frozenset[str] = frozenset(),
            protected_ids: set[uuid.UUID] | None = None) -> Item | None:
    target = project.model.item_type(type_key)
    plan = _target_fields(project, type_key)
    fields = {}
    for name, raw in obj.fields.items():
        key = plan.get(norm(name))
        if key and (value := _field_value(target, key, raw)) is not None:  # type: ignore[arg-type]
            fields[key] = value
    title = re.sub(r"\s+", " ", obj.name or obj.ext_id).strip()[:500] or obj.ext_id
    description = richtext.canonical(obj.text) if obj.html else richtext.plain_to_html(obj.text or "")
    digest = obj.digest()
    data = {"kind": obj.kind, "hash": digest, "path": " / ".join(obj.path)}
    if known is not None:
        item = db.get(Item, known[0])
        ref = known[1]
        if item is None or item.deleted_at is not None:
            warnings.append(f"{obj.name[:60]}: the item it was imported into has been deleted — skipped")
            actions["skipped"] += 1
            return None
        is_protected = item.state in protected
        if is_protected and protected_ids is not None:
            protected_ids.add(item.id)
        if ref is not None and ref.data.get("hash") == digest:
            if ref.url != obj.url:  # the address is not part of the change hash: a new link template still arrives
                ref.url = obj.url
            actions["unchanged"] += 1
            return item
        if is_protected:
            actions["protected"] += 1
            label = s.label if (s := state_def(project, item)) else item.state
            warnings.append(f"{item.key} is in the protected state '{label}' — not updated")
            return item
        if ref is not None and ref.data.get("version") not in (None, item.version_no):
            actions["conflicts"] += 1
            warnings.append(f"{item.key} changed in Ariadne and in the source since the last import — not overwritten")
            return item
        if is_frozen(project, item):
            actions["frozen"] += 1
            warnings.append(f"{item.key} is frozen ({item.state}); revise it to take over the change")
            return item
        before = item.version_no
        items_svc.update_item(db, project, actor, item, items_svc.ContentChange(
            title=title, description=description, fields={**{k: None for k in plan.values() if k in item.fields
                                                              and k in {plan.get(norm(n)) for n in obj.fields}},
                                                          **fields}), change_note=note)
        actions["updated" if item.version_no != before else "unchanged"] += 1
    else:
        # requirements go into the chosen document (architecture and tests keep their own structures)
        parent = _container(db, project, actor, doc, obj, system, note) \
            if doc is not None and target.category == "requirement" else None  # type: ignore[union-attr]
        item = items_svc.create_item(db, project, actor, type_key=type_key, title=title, description=description,
                                     fields=fields, parent=parent, kind="import", change_note=note)
        actions["created"] += 1
        ref = None
    _remember(db, project, actor, item, system, obj, {**data, "version": item.version_no}, ref)
    return item


def _remember(db: Session, project: Project, actor: User, item: Item, system: str, obj: ExtObject,
              data: dict[str, Any], ref: ExternalRef | None) -> None:
    if ref is None:
        ref = db.execute(select(ExternalRef).where(ExternalRef.item_id == item.id, ExternalRef.system == system,
                                                   ExternalRef.kind == "element",
                                                   ExternalRef.external_id == obj.ext_id)).scalar_one_or_none()
    data = {**obj.ref_data, **data}
    if ref is None:
        db.add(ExternalRef(project_id=project.id, item_id=item.id, system=system, kind="element",
                           external_id=obj.ext_id[:255], url=obj.url, title=obj.name[:500], status=None, data=data,
                           created_by=actor.id))
    else:
        ref.data, ref.title, ref.url = data, obj.name[:500], obj.url
    db.flush()


def _container(db: Session, project: Project, actor: User, doc: Item, obj: ExtObject, system: str,
               note: str) -> Item:
    """New items go into the chosen document, below a heading per package of the source."""
    heading_type = project.model.semantics.heading_type
    if not obj.path or not heading_type or project.model.item_type(heading_type) is None:
        return doc
    parent = doc
    for depth in range(1, len(obj.path) + 1):
        ext = f"package:{'/'.join(obj.path[:depth])}"
        ref = db.execute(select(ExternalRef).where(ExternalRef.project_id == project.id, ExternalRef.system == system,
                                                   ExternalRef.kind == "package",
                                                   ExternalRef.external_id == ext[:255])).scalar_one_or_none()
        heading = db.get(Item, ref.item_id) if ref else None
        if heading is None or heading.deleted_at is not None:
            heading = items_svc.create_item(db, project, actor, type_key=heading_type, title=obj.path[depth - 1][:500],
                                            parent=parent, kind="import", change_note=note)
            db.add(ExternalRef(project_id=project.id, item_id=heading.id, system=system, kind="package",
                               external_id=ext[:255], title=obj.path[depth - 1][:500], data={}, created_by=actor.id))
            db.flush()
        parent = heading
    return parent
