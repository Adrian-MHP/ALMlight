"""Derivation rules over HTTP: list the rules of the project's model, preview what they propose, apply it."""

from __future__ import annotations

from contextlib import nullcontext
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user, ui_locale
from almlight.core.errors import ValidationFailed
from almlight.core.i18n import tr
from almlight.modules.assistant import gate, policy
from almlight.modules.collab.router import flush_project
from almlight.modules.derivation import llm as derive_llm
from almlight.modules.derivation import service
from almlight.modules.derivation.rules import DerivationRule, problems_by_rule
from almlight.modules.identity.models import User
from almlight.modules.projects.access import get_project
from almlight.modules.projects.models import Project

router = APIRouter(tags=["derivation"])


class QueryIn(BaseModel):
    """A selection as the item list sends it. Strict: an unknown key is refused, not dropped (a dropped key would
    widen the scope to the whole project)."""

    model_config = ConfigDict(extra="forbid")
    q: str | None = None
    types: list[str] | None = None
    conditions: list[dict[str, Any]] | None = None
    ql: str | None = None


class ScopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root: str | None = Field(default=None, max_length=32,
                             description="An item: the rules run for it and everything below it (structural links)")
    keys: list[str] | None = Field(default=None, max_length=service.MAX_SCOPE, description="Item keys")
    query: str | QueryIn | None = Field(default=None, description="A query-language text, or a selection as in the "
                                                                     "bulk edit")
    through: str | None = Field(default=None, max_length=60,
                                description="Step from every scope item to the items it links to ('type'), or from "
                                            "which it is linked ('type:in'); the rules run for those")


class ModelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=200, description="The language model (default: the first this "
                                                                    "project may use)")
    only_unmatched: bool = Field(default=True, description="Ask only about items no rule covers")
    answers: dict[str, Any] | None = Field(
        default=None, max_length=derive_llm.MAX_MODEL_SOURCES * 2,
        description="The answers the preview showed (item key -> answer, each with the 'version' of the item and the "
                    "'mac' signature the server put on it). An apply sends them back unchanged and the model is not "
                    "asked again; a preview that sends them is not asked either. An answer without a valid signature "
                    "is refused (422), one for an item that changed since is a conflict (409)")


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: ScopeIn
    source: Literal["rules", "model"] = Field(default="rules", description="Who writes the proposals")
    model: ModelIn | None = None
    rules: list[str] | None = Field(default=None, max_length=100, description="Rule keys; default all")
    dry_run: bool = True
    exclude: list[str] = Field(default_factory=list, max_length=service.MAX_EXCLUDE,
                               description="Proposal ids of the preview that are not applied")
    confirm: dict[str, str] | None = Field(
        default=None, max_length=service.MAX_EXCLUDE + service.MAX_PROPOSALS,
        description="Needed to apply: proposal id -> digest, as the preview showed them. An apply that would write "
                    "anything outside this set (or with another digest) is refused with 409")


def _rule_out(rule: DerivationRule, state: str, problems: list[str], locale: str, project: Project) -> dict[str, Any]:
    def word(text: str | None) -> str | None:
        return project.model.translations.get(locale, {}).get(text, text) if text and locale != "en" else text

    return {"key": rule.key, "label": word(rule.label), "description": word(rule.description),
            "scope_types": rule.scope_types, "when": rule.when,
            "proposes": [{"id": e.id, "type": e.type, "title": e.title} for e in rule.items],
            "links": [{"type": e.link, "from": e.from_, "to": e.to} for e in rule.links],
            "state": state, "problems": problems}


@router.get("/projects/{project_key}/derivation/rules", summary="The derivation rules of the project's model")
def list_rules(project_key: str, user: User = Depends(current_user), db: Session = Depends(get_db),
               locale: str = Depends(ui_locale)) -> dict[str, Any]:
    """Every rule with its validation state against the model as it is now. A rule a manager adds or changes must
    fit the model; a rule that stops fitting because the model lost a field, type or link stays and is ``invalid``
    with its reasons (it is not run). Every project member may read the rules (they are part of the information
    model, which every member can read)."""
    project = get_project(db, project_key, user)
    out = []
    broken = problems_by_rule(project.model.derivation_rules, project.model)
    for rule in project.model.derivation_rules:
        problems = broken.get(rule.key, [])
        out.append(_rule_out(rule, "valid" if not problems else "invalid", problems, locale, project))
    return {"rules": out, "model": _model_out(project, locale),
            "limits": {"proposals": service.MAX_PROPOSALS, "scope": service.MAX_SCOPE,
                       "model_sources": derive_llm.MAX_MODEL_SOURCES}}


def _model_out(project: Project, locale: str) -> dict[str, Any] | None:
    """The template's language-model block (None = the feature is off) and the models this project may use."""
    block = project.model.derivation_model
    if block is None:
        return None
    problems = service.model_block_problems(project)
    words = project.model.translations.get(locale, {}) if locale != "en" else {}
    return {"label": words.get(block.label, block.label),
            "description": words.get(block.description, block.description) if block.description else None,
            "scope_types": block.scope_types, "when": block.when,
            "proposes": [{"id": e.id, "type": e.type, "slots": e.from_model} for e in block.items],
            "state": "valid" if not problems else "invalid", "problems": problems,
            "local_only": policy.local_only(project),
            "models": [{"id": m.id, "label": m.label, "provider": m.provider, "local": m.local, "note": m.note}
                       for m in policy.allowed(project)]}


@router.post("/projects/{project_key}/derivation/run",
             summary="Preview (dry_run, default) or apply what the derivation rules propose for a scope")
def run(project_key: str, body: RunIn, user: User = Depends(current_user), db: Session = Depends(get_db),
        locale: str = Depends(ui_locale)) -> dict[str, Any]:
    """Previewing needs the contributor role as well as applying: a preview reads the structure and the rules of the
    project and names what a person could create. A dry run writes, audits and notifies nothing — except that a preview
    that asks a language model audits the question (``derivation.model_asked``), and that such a preview is refused with
    429 while the process already runs its limit of model calls."""
    project = get_project(db, project_key, user, "contributor")
    scope = service.Scope(root=body.scope.root, keys=body.scope.keys, query=body.scope.query,
                          through=body.scope.through)
    side = None
    if body.source == "model":
        if body.rules:
            raise ValidationFailed("'rules' belongs to the source 'rules'; the language model uses the template's "
                                   "derivation_model block")
        given = body.model.answers if body.model else None
        if not body.dry_run and given is None:
            raise ValidationFailed("Applying needs the answers of the preview ('model.answers')")
        side = service.model_side(project, body.model.id if body.model else None,
                                  body.model.only_unmatched if body.model else True, given)
    elif body.model is not None:
        raise ValidationFailed("'model' belongs to the source 'model'")
    if not body.dry_run and body.confirm is None:
        raise ValidationFailed("Applying needs 'confirm': the ids and digests of the proposals of the preview")
    if not body.dry_run:
        flush_project(project.id)  # unsaved co-edited text is saved before an item is updated
        service.lock_project(db, project)
    asks = side is not None and side.given is None  # a preview that has to ask the model: limited, and slow
    with gate.slot(user.id) if asks else nullcontext():
        plan = service.build_plan(db, project, user, scope, body.rules, body.exclude, side)
    warnings = list(plan.warnings)
    if plan.unknown_excluded:
        warnings.append(f"Unknown proposal id(s) in exclude were ignored: {', '.join(plan.unknown_excluded[:5])}")
    errors: list[str] = []
    applied = False
    result: dict[str, Any] = {}
    if not body.dry_run:
        service.check_confirmed(plan, body.confirm or {})
        result = service.apply_plan(db, project, user, plan, scope)
        applied = result["applied"]
        warnings += result["warnings"]
        errors += result["errors"]
    body_out = {
        "dry_run": body.dry_run, "applied": applied, "summary": service.summary(plan),
        "proposals": [service.proposal_out(project, g, lambda t: tr(t, locale)) for g in plan.groups],
        "warnings": [tr(w, locale) for w in warnings][:300], "errors": [tr(e, locale) for e in errors][:300],
    }
    if result:
        body_out["done"] = result["counts"]
    if side is not None:
        body_out["model_run"] = {"id": side.model.id, "label": side.model.label, "local": side.model.local,
                                 "only_unmatched": side.only_unmatched, "asked": side.asked,
                                 "answers": service.signed_answers(project, side)}
    if body.dry_run:
        db.rollback()  # nothing was written; end the read transaction
    else:
        db.commit()
    return body_out

