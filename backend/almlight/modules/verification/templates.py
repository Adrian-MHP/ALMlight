"""Test run templates: a template is an item of its own type (``semantics.test_run_template_type``) that carries the
properties and the selection rule of new runs. A run created from it copies the fields both types share, applies the
rule once and links back to the template (``created_from``) — the runs of one template are its group (ADR-0037).

The feature is on when the model has the template type, the link and the run type.
"""

from __future__ import annotations

import uuid
from datetime import UTC
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.orm import Session

from almlight.core.db import utcnow
from almlight.core.errors import DomainError, Locked, NotFound, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.identity.models import User
from almlight.modules.items import service as items_svc
from almlight.modules.items.fields import keyvalue_pairs
from almlight.modules.items.lifecycle import state_def
from almlight.modules.items.models import Item
from almlight.modules.links import service as links_svc
from almlight.modules.projects.models import Project
from almlight.modules.verification import selection, service
from almlight.modules.verification.schemas import FromTemplateIn, SelectionIn, SelectionQuery
from almlight.modules.workflow import engine

# template field keys that hold the rule (they exist on the template type only)
RULE_DOCUMENT, RULE_BASELINE, RULE_QUERY = "selection_document", "selection_baseline", "selection_query"


def enabled(project: Project) -> bool:
    sem = project.model.semantics
    return bool(sem.test_run_template_type and project.model.item_type(sem.test_run_template_type)
                and sem.test_run_type and project.model.item_type(sem.test_run_type)
                and project.model.link_type(sem.test_run_template_link))


def require_enabled(project: Project) -> None:
    if not enabled(project):
        raise ValidationFailed("The information model has no test run templates")


def get_template(db: Session, project: Project, key: str) -> Item:
    item = items_svc.get_item(db, project, key)
    if item.type_key != project.model.semantics.test_run_template_type:
        raise NotFound(f"Item '{item.key}' is not a test run template")
    return item


def _baseline_choice(template: Item, override: str | None) -> uuid.UUID | None:
    """The baseline of the rule: the caller's override (``"live"`` = none), else the template's own."""
    raw = template.fields.get(RULE_BASELINE) if override is None else (None if override == "live" else override)
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        raise ValidationFailed(f"'{raw}' is not a baseline id") from None


def rule_of(template: Item, baseline: str | None = None, variant: str | None = None) -> SelectionIn | None:
    """The template's selection rule as a selection (None for a manual template). A rule that is not a valid selection
    (e.g. a document reference too long to be a key) is the template's fault: a 422 rule error, never a 500."""
    doc = (template.fields.get(RULE_DOCUMENT) or "").strip()
    ql = (template.fields.get(RULE_QUERY) or "").strip()
    try:
        if doc:
            return SelectionIn(source="document", document=doc, baseline=_baseline_choice(template, baseline),
                               variant=variant)
        if ql:
            return SelectionIn(source="query", query=SelectionQuery(ql=ql), variant=variant)
    except PydanticValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        raise _rule_error(template, ValidationFailed(str(first.get("msg") or "invalid rule"))) from None
    return None


def _rule_error(template: Item, exc: DomainError) -> ValidationFailed:
    return ValidationFailed(f"The selection rule of {template.key} cannot be applied: {exc.message}")


def preview(db: Session, project: Project, user: User, template: Item, *, baseline: str | None = None,
            variant: str | None = None) -> dict[str, Any]:
    """What the template's rule selects right now (no run is created)."""
    # the run created from the template gets its variant (the template's, unless overridden): preview what it selects
    own = str(template.fields.get("variant") or "").strip().upper()
    if not variant and own and service._is_variant(db, project, own):
        variant = own
    sel = rule_of(template, baseline, variant)
    if sel is None:
        return {"dry_run": True, "source": None, "document": None, "baseline": None, "counts": {}, "added": 0,
                "truncated": False, "candidates": []}
    try:
        res = selection.resolve(db, project, None, sel, user)
    except DomainError as exc:
        raise _rule_error(template, exc) from None
    return selection.to_json(res, dry_run=True)


def _merge_parameters(template: Any, given: Any) -> list[dict[str, str]]:
    """Template parameters overlaid by the given ones, by key (the given value wins, order of first appearance)."""
    merged: dict[str, str] = {}
    try:
        for source in (template or [], given or []):
            for p in keyvalue_pairs(source):
                merged[p["key"]] = p["value"]
    except ValueError as exc:
        raise ValidationFailed(f"Invalid {'field'} values", {"fields": {"parameters": f"Parameters {exc}"}}) from None
    return [{"key": k, "value": v} for k, v in merged.items()]


def _start_if_plain(db: Session, project: Project, actor: User, run: Item) -> bool:
    wf = project.model.workflow_for(run.type_key)
    t = wf.transition("start") if wf else None
    if t is None or run.state not in t.from_ or t.approval or t.signature or t.comment_required:
        return False
    engine.execute_transition(db, project, actor, run, "start")
    return True


def instantiate(db: Session, project: Project, actor: User, body: FromTemplateIn) -> dict[str, Any]:
    """Create a run from a template — all or nothing (the caller commits; any error leaves nothing behind)."""
    require_enabled(project)
    sem = project.model.semantics
    template = get_template(db, project, body.template)
    st = state_def(project, template)
    if st is not None and st.category == "obsolete":
        raise Locked(f"Template '{template.key}' is obsolete — reactivate it first")
    if body.variant and not service._is_variant(db, project, body.variant.strip().upper()):
        # the same refusal as the preview's: no run is created for a variant the project does not have
        raise _rule_error(template, NotFound(f"Variant '{body.variant}' not found in project {project.key}"))
    run_type = project.model.item_type(sem.test_run_type)
    fields: dict[str, Any] = {k: v for k, v in template.fields.items()
                              if (f := run_type.field(k)) is not None and not f.computed}
    for key in ("build", "environment", "variant", "planned_date"):
        value = getattr(body, key)
        if value not in (None, ""):
            fields[key] = value
    params_field = sem.test_run_parameters_field
    if body.parameters is not None or fields.get(params_field):
        fields[params_field] = _merge_parameters(template.fields.get(params_field), body.parameters)
    stamp = f" {utcnow().astimezone(UTC):%Y-%m-%d %H:%M}"
    title = (body.title or "").strip() or f"{template.title[:items_svc.MAX_TITLE - len(stamp)]}{stamp}"
    run = items_svc.create_item(db, project, actor, type_key=run_type.key, title=title, fields=fields)
    links_svc.create_link(db, project, actor, type_key=sem.test_run_template_link, source=run, target=template)
    added, counts, candidates = 0, {}, []
    sel = rule_of(template, body.baseline, None)
    if sel is not None:
        try:
            applied = selection.apply(db, project, actor, run, sel)
        except DomainError as exc:
            raise _rule_error(template, exc) from None
        added, counts = applied.added, applied.resolved.counts
        candidates = selection.to_json(applied.resolved, dry_run=False, added=added)["candidates"]
    started = _start_if_plain(db, project, actor, run) if body.start else False
    audit.record(db, actor=actor, action="testrun.created_from_template", entity_type="item", entity_id=run.id,
                 project_id=project.id, summary=f"Created {run.key} from template {template.key}",
                 details={"template": template.key, "added": added, "started": started,
                          "rule": sel.source if sel else None}, related_ids=[run.id, template.id])
    return {"run": {"key": run.key, "title": run.title, "state": run.state}, "added": added, "counts": counts,
            "candidates": candidates, "started": started}
