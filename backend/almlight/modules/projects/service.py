from __future__ import annotations

import re
import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from almlight.core.errors import Conflict, NotFound, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.derivation.model_rules import problems as model_block_problems
from almlight.modules.derivation.rules import MAX_RULES, problems_by_rule
from almlight.modules.identity.models import User
from almlight.modules.items.models import Item, ItemVersion
from almlight.modules.links.models import Link
from almlight.modules.projects.marking import AUDIT_CHANGED
from almlight.modules.projects.metamodel import ROLE_RANK, available_templates, dump_config, parse_config
from almlight.modules.projects.models import Project, ProjectMember
from almlight.modules.workflow.models import ApprovalRequest

PROJECT_KEY_RE = re.compile(r"^[A-Z][A-Z0-9]{1,15}$")


def clean_key(key: str | None) -> str:
    """A project key as it may be stored: upper case, 2-16 letters and digits. The key ends up in file names and in
    the ``X-Ariadne-Marking`` header, so every way of creating a project (also an archive import) checks it here."""
    key = (key or "").strip().upper()
    if not PROJECT_KEY_RE.match(key):
        raise ValidationFailed("Project key: 2-16 characters, uppercase letters and digits, starting with a letter")
    return key


def create_project(db: Session, actor: User, *, key: str, name: str, template_key: str,
                   description: str | None = None) -> Project:
    key = clean_key(key)
    if not (name or "").strip():
        raise ValidationFailed("Project name is required")
    templates = available_templates()
    if template_key not in templates:
        raise ValidationFailed(f"Unknown template '{template_key}'", {"available": sorted(templates)})
    if db.execute(select(Project.id).where(Project.key == key)).scalar():
        raise Conflict(f"Project key '{key}' is already in use")
    project = Project(key=key, name=name.strip()[:200], description=description, template_key=template_key,
                      config=dump_config(templates[template_key]), created_by=actor.id)
    db.add(project)
    db.flush()
    db.add(ProjectMember(project_id=project.id, user_id=actor.id, role="manager"))
    audit.record(db, actor=actor, action="project.created", entity_type="project", entity_id=project.id,
                 project_id=project.id, summary=f"Created project {key} from template '{template_key}'")
    return project


UNSET: Any = object()


def update_project(db: Session, actor: User, project: Project, *, name: str | None = None,
                   description: str | None = None, open_role: Any = UNSET) -> Project:
    if name is not None:
        if not name.strip():
            raise ValidationFailed("Project name is required")
        project.name = name.strip()[:200]
    if description is not None:
        project.description = description
    if open_role is not UNSET and open_role != project.open_role:
        if open_role is not None and open_role not in ("viewer", "contributor", "reviewer"):
            raise ValidationFailed("The role for all users must be viewer, contributor or reviewer")
        project.open_role = open_role
        db.flush()  # the listener on flush drops the access caches
        audit.record(db, actor=actor, action="project.open_role", entity_type="project", entity_id=project.id,
                     project_id=project.id, details={"open_role": open_role},
                     summary=(f"Every signed-in user now has the role {open_role} in {project.key}" if open_role
                              else f"{project.key} is open to members only"))
    audit.record(db, actor=actor, action="project.updated", entity_type="project", entity_id=project.id,
                 project_id=project.id, summary=f"Updated project {project.key}")
    return project


def lock_project(db: Session, project: Project) -> None:
    """Take the project's row lock until the transaction ends, so that two changes of the model or of the marking
    (a level removed while it is being made the default) run one after the other. Item edits do not take it.

    The row is **reloaded under the lock**: ``config``, ``config_version`` and ``marking`` of the loaded project are
    what the change that held the lock before us committed, not what they were when this request began. The lock is
    ``FOR NO KEY UPDATE`` (``key_share``): an item or a link insert takes ``FOR KEY SHARE`` on the project row through
    its foreign key, which ``FOR UPDATE`` would conflict with (and could deadlock against the audit lock of a bulk
    import)."""
    db.flush()  # a refresh drops what is not yet written
    db.refresh(project, with_for_update={"key_share": True})


def set_marking(db: Session, actor: User, project: Project, marking: str | None) -> Project:
    """Set the project's default information classification: a level of the model's ``markings``, or ``None`` for
    unmarked. Labelling only: nobody gains or loses access (ADR-0050). Audited as ``project.marking_changed``."""
    lock_project(db, project)  # one change of the model or the marking at a time (see ``update_config``)
    marks = project.model.markings  # read under the lock: the levels another change has just committed
    if marking is not None and marking not in {m.key for m in marks}:
        raise ValidationFailed(f"Unknown marking '{marking}'" if marks else "The model has no marking levels",
                               {"markings": [m.key for m in marks]})
    if marking == project.marking:
        return project
    old = project.marking
    project.marking = marking
    db.flush()
    label = next((m.label for m in marks if m.key == marking), None)
    audit.record(db, actor=actor, action=AUDIT_CHANGED, entity_type="project", entity_id=project.id,
                 project_id=project.id, details={"from": old, "to": marking},
                 summary=(f"The marking of {project.key} is now {label}" if marking
                          else f"{project.key} is no longer marked"))
    return project


def _check_markings(db: Session, project: Project, new: Any) -> list[str]:
    """A level that is in use — the project's default or the value of an item (head or any older version) — cannot
    leave the model, and the field that carries it cannot be unbound or moved while items hold a value."""
    old_keys = {m.key for m in project.model.markings}
    gone = old_keys - {m.key for m in new.markings}
    problems: list[str] = []
    if project.marking and project.marking not in {m.key for m in new.markings}:
        problems.append(f"Marking level '{project.marking}' is the project's marking and cannot be removed")
    old_field = project.model.semantics.marking_field
    if not old_field or not old_keys:
        return problems
    # values the items hold now, and in older versions (an archive or a baseline still shows them)
    used: set[str] = set()
    for table in (Item, ItemVersion):
        col = table.fields[old_field].astext
        stmt = select(col).where(col.in_(sorted(old_keys))).distinct()
        if table is ItemVersion:
            stmt = stmt.join(Item, Item.id == ItemVersion.item_id).where(Item.project_id == project.id)
        else:
            stmt = stmt.where(Item.project_id == project.id)
        used |= {v for v in db.execute(stmt).scalars()}
    for key in sorted(used & gone):
        problems.append(f"Marking level '{key}' is in use by items and cannot be removed")
    if used and new.semantics.marking_field != old_field:
        problems.append(f"The marking field '{old_field}' holds levels on items and cannot be unbound or renamed")
    return problems


def _check_changed_rules(project: Project, new: Any) -> None:
    """A derivation rule a manager adds or changes must fit the model. A rule that is unchanged but no longer fits —
    because the model lost a field, type or link the rule names — is kept and listed as invalid (it is not run), so that
    changing the model, or taking over a template's additions, never fails because of a rule that was already there."""
    old = {r.key: r.model_dump(by_alias=True) for r in project.model.derivation_rules}
    bad = problems_by_rule(new.derivation_rules, new)
    messages = [f"derivation rule '{r.key}': {m}" for r in new.derivation_rules if r.key in bad
                and old.get(r.key) != r.model_dump(by_alias=True) for m in bad[r.key]]
    errors = [{"loc": ["derivation_rules"], "msg": m} for m in messages[:10]]
    block = new.derivation_model  # the language-model block is judged the same way: new or changed must fit
    if block is not None and (project.model.derivation_model is None
                              or project.model.derivation_model.model_dump(by_alias=True)
                              != block.model_dump(by_alias=True)):
        errors += [{"loc": ["derivation_model"], "msg": f"derivation_model: {m}"}
                   for m in model_block_problems(block, new)[:10]]
    if errors:
        raise ValidationFailed("Invalid configuration", {"errors": errors})


def update_config(db: Session, actor: User, project: Project, config: dict[str, Any]) -> Project:
    """Replace the information model after checking it is valid and compatible with existing data."""
    try:
        new = parse_config(config)
    except ValidationError as exc:
        raise ValidationFailed("Invalid configuration", {"errors": [
            {"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]}) from None
    lock_project(db, project)  # first: everything below is judged against the model as it is now
    _check_changed_rules(project, new)
    problems = []
    used_types = db.execute(
        select(Item.type_key).where(Item.project_id == project.id, Item.deleted_at.is_(None)).distinct()
    ).scalars().all()
    for t in used_types:
        if new.item_type(t) is None:
            problems.append(f"Item type '{t}' is in use and cannot be removed")
    for t, state in db.execute(
        select(Item.type_key, Item.state).where(Item.project_id == project.id, Item.deleted_at.is_(None))
        .group_by(Item.type_key, Item.state)
    ).all():
        wf = new.workflow_for(t)
        if state is not None and (wf is None or wf.state(state) is None):
            problems.append(f"State '{state}' of type '{t}' is in use and must stay in its workflow")
    used_links = db.execute(
        select(Link.type_key).where(Link.project_id == project.id, Link.deleted_at.is_(None)).distinct()
    ).scalars().all()
    for lk in used_links:
        if new.link_type(lk) is None:
            problems.append(f"Link type '{lk}' is in use and cannot be removed")
    old_prefixes = {t.key: t.prefix for t in project.model.item_types}
    for t in new.item_types:
        if t.key in used_types and old_prefixes.get(t.key) not in (None, t.prefix):
            problems.append(f"Prefix of '{t.key}' cannot change while items exist")
    problems += _check_markings(db, project, new)
    if problems:
        raise Conflict("The configuration is not compatible with existing data", {"problems": problems})
    old_version = project.config_version
    project.config = dump_config(new)
    project.config_version = old_version + 1
    audit.record(db, actor=actor, action="project.config_changed", entity_type="project", entity_id=project.id,
                 project_id=project.id,
                 summary=f"Changed information model of {project.key} (v{old_version} -> v{project.config_version})")
    return project


def set_member(db: Session, actor: User, project: Project, user: User, role: str, *,
               hours_per_day: float | None = None) -> ProjectMember:
    if role not in ROLE_RANK:
        raise ValidationFailed(f"role must be one of {list(ROLE_RANK)}")
    member = db.get(ProjectMember, (project.id, user.id))
    if member is None:
        member = ProjectMember(project_id=project.id, user_id=user.id, role=role)
        db.add(member)
    else:
        if member.role == "manager" and role != "manager":
            _ensure_other_manager(db, project, user.id)
        member.role = role
    if hours_per_day is not None:
        member.hours_per_day = round(hours_per_day, 2)
    db.flush()  # the listener on flush drops the access caches
    hours = f", {member.hours_per_day:g} h/day" if hours_per_day is not None else ""
    audit.record(db, actor=actor, action="member.set", entity_type="project", entity_id=project.id,
                 project_id=project.id, summary=f"{user.username} is now {role} in {project.key}{hours}")
    return member


def remove_member(db: Session, actor: User, project: Project, user_id: uuid.UUID) -> None:
    member = db.get(ProjectMember, (project.id, user_id))
    if member is None:
        raise NotFound("Member not found")
    if member.role == "manager":
        _ensure_other_manager(db, project, user_id)
    db.delete(member)
    db.flush()  # the listener on flush drops the access caches, after the row is gone
    user = db.get(User, user_id)
    audit.record(db, actor=actor, action="member.removed", entity_type="project", entity_id=project.id,
                 project_id=project.id, summary=f"Removed {user.username if user else user_id} from {project.key}")


def _ensure_other_manager(db: Session, project: Project, user_id: uuid.UUID) -> None:
    others = db.execute(
        select(func.count()).select_from(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.role == "manager", ProjectMember.user_id != user_id)
    ).scalar_one()
    if others == 0:
        raise ValidationFailed("A project needs at least one manager")


def stats(db: Session, project: Project) -> dict[str, Any]:
    model = project.model
    by_type: dict[str, dict[str, int]] = {}
    for type_key, state, n in db.execute(
        select(Item.type_key, Item.state, func.count()).where(Item.project_id == project.id,
                                                              Item.deleted_at.is_(None))
        .group_by(Item.type_key, Item.state)
    ).all():
        by_type.setdefault(type_key, {})[state or "-"] = n
    suspect = db.execute(
        select(func.count()).select_from(Link).where(Link.project_id == project.id, Link.suspect.is_(True),
                                                     Link.deleted_at.is_(None))
    ).scalar_one()
    pending = db.execute(
        select(func.count()).select_from(ApprovalRequest).where(ApprovalRequest.project_id == project.id,
                                                                ApprovalRequest.status == "pending")
    ).scalar_one()
    open_changes = 0
    for t in model.item_types:
        if t.category != "change":
            continue
        wf = model.workflow(t.workflow)
        for state, n in by_type.get(t.key, {}).items():
            s = wf.state(state) if wf else None
            if s is None or s.category not in ("closed", "released", "obsolete"):
                open_changes += n
    return {"items_by_type": by_type, "suspect_links": suspect, "pending_approvals": pending,
            "open_changes": open_changes,
            "total_items": sum(sum(v.values()) for v in by_type.values())}


# --- template updates --------------------------------------------------------------------------------------


def template_updates(project: Project) -> dict[str, Any]:
    """Additive differences between the project's information model and the shipped template it came from."""
    shipped = available_templates().get(project.template_key)
    cfg = project.model
    empty = {"template": project.template_key, "available": False, "count": 0, "item_types": [], "fields": [],
             "link_types": [], "link_attributes": [], "link_endpoints": [], "workflows": [], "translations": [],
             "derivation_rules": [], "derivation_model": [], "markings": [], "skipped": []}
    if shipped is None:
        return empty
    out = dict(empty, available=True, template_version=shipped.version)
    used_prefixes = {t.prefix for t in cfg.item_types}
    for t in shipped.item_types:
        current = cfg.item_type(t.key)
        if current is None:
            if t.prefix in used_prefixes:
                out["skipped"].append(f"Item type '{t.key}': prefix {t.prefix} is already used")
                continue
            out["item_types"].append({"key": t.key, "label": t.label, "prefix": t.prefix})
        else:
            for f in t.fields:
                if current.field(f.key) is None:
                    out["fields"].append({"type": t.key, "key": f.key, "label": f.label, "field_type": f.type})
    new_types = {x["key"] for x in out["item_types"]}
    known_types = {t.key for t in cfg.item_types} | new_types
    for lt in shipped.link_types:
        current = cfg.link_type(lt.key)
        if current is None:
            out["link_types"].append({"key": lt.key, "label": lt.label})
            continue
        for a in lt.attributes:
            if not any(x.key == a.key for x in current.attributes):
                out["link_attributes"].append({"link": lt.key, "key": a.key, "label": a.label})
        add_src = [x for x in lt.sources
                   if x not in current.sources and "*" not in current.sources and x in known_types]
        add_tgt = [x for x in lt.targets
                   if x not in current.targets and "*" not in current.targets and x in known_types]
        if add_src or add_tgt:
            out["link_endpoints"].append({"link": lt.key, "sources": add_src, "targets": add_tgt})
    for w in shipped.workflows:
        if cfg.workflow(w.key) is None and any(t.workflow == w.key for t in shipped.item_types
                                               if t.key in new_types or cfg.item_type(t.key)):
            out["workflows"].append({"key": w.key, "label": w.label})
    for loc, labels in shipped.translations.items():
        have = cfg.translations.get(loc, {})
        missing = [k for k in labels if k not in have]
        if missing:
            out["translations"].append({"locale": loc, "count": len(missing)})
    _offer_rules(project, shipped, out)
    if shipped.markings and not cfg.markings:  # the levels only; binding a field to them is the manager's decision
        out["markings"].append({"count": len(shipped.markings)})
    out["count"] = sum(len(out[k]) for k in ("item_types", "fields", "link_types", "link_attributes",
                                              "link_endpoints", "workflows", "translations", "derivation_rules",
                                              "derivation_model", "markings"))
    return out


def _offer_model_block(project: Project, shipped: Any, out: dict[str, Any]) -> None:
    """The shipped language-model block, when the project has none (never replaced, like a rule), if it fits."""
    block = shipped.derivation_model
    if block is None:
        return
    if project.model.derivation_model is not None:
        if project.model.derivation_model.model_dump(by_alias=True) != block.model_dump(by_alias=True):
            out["skipped"].append("Language-model proposals (derivation_model): the project's own version is kept")
        return
    try:
        merged = parse_config(_additions_config(project, shipped, out))
    except ValidationError:
        merged = project.model
    bad = model_block_problems(block, merged)
    if bad:
        out["skipped"].append(f"Language-model proposals (derivation_model) do not fit the model: {bad[0]}")
    else:
        out["derivation_model"].append({"label": block.label})


def _offer_rules(project: Project, shipped: Any, out: dict[str, Any]) -> None:
    """Derivation rules the shipped template has and the project's model does not (by key). Additive like the rest: a
    rule the project already has is never replaced, also when it differs (it may be tailored). A rule is offered only
    if it fits the model the takeover leads to (the item types, fields and links taken over with it count)."""
    _offer_model_block(project, shipped, out)
    have = {r.key: r for r in project.model.derivation_rules}
    new = []
    for rule in shipped.derivation_rules:
        mine = have.get(rule.key)
        if mine is None:
            new.append(rule)
        elif mine.model_dump(by_alias=True) != rule.model_dump(by_alias=True):
            out["skipped"].append(f"Derivation rule '{rule.key}': the project's own version is kept")
    if not new:
        return
    try:
        merged = parse_config(_additions_config(project, shipped, out))
    except ValidationError:
        merged = project.model
    bad = problems_by_rule(new, merged)
    room = MAX_RULES - len(have)
    for rule in new:
        if rule.key in bad:
            out["skipped"].append(f"Derivation rule '{rule.key}' does not fit the model: {bad[rule.key][0]}")
        elif room <= 0:
            out["skipped"].append(f"Derivation rule '{rule.key}': the model already has {MAX_RULES} rules")
        else:
            room -= 1
            out["derivation_rules"].append({"key": rule.key, "label": rule.label})


def apply_template_updates(db: Session, actor: User, project: Project) -> dict[str, Any]:
    lock_project(db, project)  # first: the additions are built from the model as it is now, not as it was loaded
    diff = template_updates(project)
    if not diff["count"]:
        return diff
    shipped = available_templates()[project.template_key]
    cfg = _additions_config(project, shipped, diff)
    wanted = {r["key"] for r in diff["derivation_rules"]}
    cfg.setdefault("derivation_rules", []).extend(
        r.model_dump(mode="json", by_alias=True) for r in shipped.derivation_rules if r.key in wanted)
    if diff["derivation_model"]:
        cfg["derivation_model"] = shipped.derivation_model.model_dump(mode="json", by_alias=True)
    if diff["markings"]:
        cfg["markings"] = [m.model_dump(mode="json") for m in shipped.markings]
    update_config(db, actor, project, cfg)
    audit.record(db, actor=actor, action="project.template_updated", entity_type="project", entity_id=project.id,
                 project_id=project.id, summary=f"Took over {diff['count']} additions from template "
                 f"'{project.template_key}' v{diff.get('template_version')}", details=diff)
    return diff


def _additions_config(project: Project, shipped: Any, diff: dict[str, Any]) -> dict[str, Any]:
    """The project's model as a config dict with the additions of ``diff`` (item types, fields, links, workflows,
    translations) taken over from the shipped template."""
    cfg = dump_config(project.model)
    by_type = {t["key"]: t for t in cfg["item_types"]}
    by_link = {lt["key"]: lt for lt in cfg["link_types"]}
    wf_keys = {w["key"] for w in diff["workflows"]}
    for w in shipped.workflows:
        if w.key in wf_keys:
            cfg["workflows"].append(w.model_dump(mode="json", by_alias=True))
    for t in shipped.item_types:
        if any(x["key"] == t.key for x in diff["item_types"]):
            cfg["item_types"].append(t.model_dump(mode="json", by_alias=True))
        for f in t.fields:
            if any(x["type"] == t.key and x["key"] == f.key for x in diff["fields"]):
                by_type[t.key]["fields"].append(f.model_dump(mode="json", by_alias=True))
    for lt in shipped.link_types:
        if any(x["key"] == lt.key for x in diff["link_types"]):
            cfg["link_types"].append(lt.model_dump(mode="json", by_alias=True))
            continue
        for a in lt.attributes:
            if any(x["link"] == lt.key and x["key"] == a.key for x in diff["link_attributes"]):
                by_link[lt.key]["attributes"].append(a.model_dump(mode="json", by_alias=True))
        for ep in diff["link_endpoints"]:
            if ep["link"] == lt.key:
                by_link[lt.key]["sources"] += ep["sources"]
                by_link[lt.key]["targets"] += ep["targets"]
    for entry in diff["translations"]:
        own = cfg.setdefault("translations", {}).setdefault(entry["locale"], {})
        for k, v in shipped.translations.get(entry["locale"], {}).items():
            own.setdefault(k, v)  # tailored translations of the project are kept
    return cfg
