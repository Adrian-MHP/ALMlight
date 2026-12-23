from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.db import get_db
from almlight.core.deps import current_user
from almlight.core.errors import ValidationFailed
from almlight.core.schemas import Ok, RedactedRef, UserDirectory
from almlight.modules.bom.views import resolve_view
from almlight.modules.identity.models import User
from almlight.modules.items import service as items_svc
from almlight.modules.items.models import Item
from almlight.modules.items.schemas import ItemOut, items_out
from almlight.modules.links import service
from almlight.modules.links.models import Link
from almlight.modules.projects.access import get_project, may_read, redacted_ref
from almlight.modules.projects.models import Project

router = APIRouter(prefix="/projects/{project_key}", tags=["traceability"])


class LinkIn(BaseModel):
    type: str
    source: str = Field(description="Source item key (the dependent side)")
    target: str = Field(description="Target item key; 'PROJ:KEY' for another project")
    position: float | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    applicability: str | None = None


class LinkPatch(BaseModel):
    position: float | None = None
    attributes: dict[str, Any] | None = None
    applicability: str | None = None


class ConfirmIn(BaseModel):
    comment: str | None = None


class MoveIn(BaseModel):
    parent: str = Field(description="Key of the new parent")
    position: float | None = None
    view: str | None = Field(default=None, description="The structure view whose line is moved; the lines of the "
                             "other views stay as they are (default: the default view)")


class LinkOut(BaseModel):
    id: uuid.UUID
    type: str
    label: str
    direction: str
    position: float | None
    attributes: dict[str, Any]
    applicability: str | None
    suspect: bool
    suspect_reason: str | None
    other: ItemOut | RedactedRef = Field(description="The item at the other end; for an item in a project you cannot "
                                                    "read only {project, redacted: true}")


def _resolve_target(db: Session, project, ref: str, user: User) -> Item:
    if ":" in ref:
        other_key, item_key = ref.split(":", 1)
        other = get_project(db, other_key, user)
        return items_svc.get_item(db, other, item_key)
    return items_svc.get_item(db, project, ref)


def _link_out(db: Session, project, views: list[service.LinkView], users: UserDirectory) -> list[LinkOut]:
    out = []
    projects: dict[uuid.UUID, Project] = {project.id: project}
    for v in views:
        lt = project.model.link_type(v.link.type_key)
        label = (lt.label if v.direction == "outgoing" else lt.reverse_label) if lt else v.link.type_key
        if v.other is None:
            # The other end is in a project the caller cannot read. The link stays (counts, suspect logic); the
            # reason names the changed item, and an incoming link belongs to the other project: both are withheld.
            incoming = v.direction == "incoming"
            out.append(LinkOut(id=v.link.id, type=v.link.type_key, label=label, direction=v.direction,
                               position=None if incoming else v.link.position,
                               attributes={} if incoming else v.link.attributes,
                               applicability=None if incoming else v.link.applicability, suspect=v.link.suspect,
                               suspect_reason=None, other=RedactedRef(**redacted_ref(db, v.hidden_project))))
            continue
        other_project = projects.get(v.other.project_id) or db.get(Project, v.other.project_id)
        projects[other_project.id] = other_project
        out.append(LinkOut(id=v.link.id, type=v.link.type_key, label=label, direction=v.direction,
                           position=v.link.position, attributes=v.link.attributes,
                           applicability=v.link.applicability, suspect=v.link.suspect,
                           suspect_reason=v.link.suspect_reason,
                           other=items_out(other_project, [v.other], users)[0]))
    return out


@router.get("/items/{item_key}/links", response_model=list[LinkOut])
def item_links(project_key: str, item_key: str, user: User = Depends(current_user),
               db: Session = Depends(get_db)) -> list[LinkOut]:
    project = get_project(db, project_key, user)
    item = items_svc.get_item(db, project, item_key)
    return _link_out(db, project, service.links_of(db, item, viewer=user), UserDirectory(db))


@router.post("/links", status_code=201)
def create_link(project_key: str, body: LinkIn, user: User = Depends(current_user),
                db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "contributor")
    source = items_svc.get_item(db, project, body.source)
    target = _resolve_target(db, project, body.target, user)
    link = service.create_link(db, project, user, type_key=body.type, source=source, target=target,
                               position=body.position, attributes=body.attributes, applicability=body.applicability)
    db.commit()
    return {"id": str(link.id), "type": link.type_key, "source": source.key, "target": target.key}


@router.patch("/links/{link_id}", summary="Change a link; returns the id of the new link version")
def update_link(project_key: str, link_id: uuid.UUID, body: LinkPatch, user: User = Depends(current_user),
                db: Session = Depends(get_db)) -> dict[str, Any]:
    project = get_project(db, project_key, user, "contributor")
    link = service.get_link(db, project, link_id)
    sent = body.model_fields_set
    link = service.update_link(
        db, project, user, link,
        position=body.position if "position" in sent else service._UNSET,
        attributes=body.attributes if "attributes" in sent else service._UNSET,
        applicability=(body.applicability or None) if "applicability" in sent else service._UNSET,
    )
    db.commit()
    return {"id": str(link.id)}


@router.delete("/links/{link_id}", response_model=Ok)
def delete_link(project_key: str, link_id: uuid.UUID, user: User = Depends(current_user),
                db: Session = Depends(get_db)) -> Ok:
    project = get_project(db, project_key, user, "contributor")
    service.delete_link(db, project, user, service.get_link(db, project, link_id))
    db.commit()
    return Ok()


@router.post("/links/{link_id}/confirm", response_model=Ok)
def confirm_link(project_key: str, link_id: uuid.UUID, body: ConfirmIn | None = None,
                 user: User = Depends(current_user), db: Session = Depends(get_db)) -> Ok:
    project = get_project(db, project_key, user, "contributor")
    service.confirm_link(db, project, user, service.get_link(db, project, link_id), body.comment if body else None)
    db.commit()
    return Ok()


def _line_type_for_move(project: Project, old_line: Link | None, parent: Item, item: Item,
                        within: list[str]) -> str:
    """The structural link type of the line below the new parent: the line's own type when it fits the new parent,
    else the first structural type that does. A type that does not define the attributes the line carries is refused:
    moving must not strip a quantity or a find number silently."""
    own = project.model.link_type(old_line.type_key) if old_line else None
    type_key = own.key if own is not None and own.allows(parent.type_key, item.type_key) \
        else items_svc._structural_type_for(project, parent.type_key, item.type_key, within)
    if old_line is not None:
        lt = project.model.link_type(type_key)
        defined = {a.key for a in lt.attributes} if lt else set()
        lost = sorted(k for k, v in (old_line.attributes or {}).items() if v not in (None, "") and k not in defined)
        if lost:
            raise ValidationFailed(
                f"{item.key} cannot move below {parent.key}: the link type '{lt.label if lt else type_key}' has no "
                f"attribute {', '.join(lost)}, so the line's values would be lost",
                {"link_type": type_key, "attributes": lost})
    return type_key


@router.post("/items/{item_key}/move", response_model=Ok, summary="Move an item to another parent/position")
def move_item(project_key: str, item_key: str, body: MoveIn, user: User = Depends(current_user),
              db: Session = Depends(get_db)) -> Ok:
    project = get_project(db, project_key, user, "contributor")
    item = items_svc.get_item(db, project, item_key)
    parent = items_svc.get_item(db, project, body.parent)
    # the lines of the chosen view (default: the default view and the structure no view claims); other views' lines of
    # the item are not touched, so an item can sit in the engineering and the manufacturing structure at once
    structural = resolve_view(project, body.view).links if body.view else project.model.default_scope_links()
    current = db.execute(
        select(Link).where(Link.project_id == project.id, Link.target_id == item.id,
                           Link.type_key.in_(structural), Link.deleted_at.is_(None))
    ).scalars().all()
    same = next((lk for lk in current if lk.source_id == parent.id), None)
    if same is not None:
        service.update_link(db, project, user, same, position=body.position)
    else:
        if len(current) > 1:
            raise ValidationFailed(f"{item.key} has several parents; remove the extra links first")
        old_line = current[0] if current else None
        type_key = _line_type_for_move(project, old_line, parent, item, structural)
        for lk in current:
            service.delete_link(db, project, user, lk)
        # the line travels with the item: quantity, unit, find number, effectivity and variant applicability
        carried = {k: v for k, v in (old_line.attributes if old_line else {}).items() if v not in (None, "")}
        service.create_link(db, project, user, type_key=type_key, source=parent, target=item, position=body.position,
                            attributes=carried, applicability=old_line.applicability if old_line else None)
    db.commit()
    return Ok()


@router.get("/items/{item_key}/impact")
def impact(project_key: str, item_key: str, depth: int = Query(default=8, ge=1, le=20),
           user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Impact analysis: what depends on this item (transitively) and where it is used."""
    project = get_project(db, project_key, user)
    item = items_svc.get_item(db, project, item_key)
    rows = service.impact_analysis(db, project, item, depth, viewer=user)
    users = UserDirectory(db)
    out = []
    by_type: dict[str, int] = {}
    redacted = 0
    for r in rows:
        if r["item"] is None:  # in a project the caller cannot read: counted, not described
            out.append({"item": redacted_ref(db, r["hidden_project"]), "depth": r["depth"], "via": r["via"],
                        "via_item": None, "relation": r["relation"]})
            redacted += 1
            continue
        owner = project if r["item"].project_id == project.id else db.get(Project, r["item"].project_id)
        out.append({"item": items_out(owner, [r["item"]], users)[0].model_dump(mode="json"),
                    "depth": r["depth"], "via": r["via"], "via_item": r["via_item_key"],
                    "relation": r["relation"]})
        by_type[r["item"].type_key] = by_type.get(r["item"].type_key, 0) + 1
    return {"root": item.key, "count": len(out), "by_type": by_type, "redacted": redacted, "impacted": out}


@router.get("/suspects")
def suspects(project_key: str, user: User = Depends(current_user), db: Session = Depends(get_db)
             ) -> list[dict[str, Any]]:
    project = get_project(db, project_key, user)
    src = Item.__table__.alias("src")
    tgt = Item.__table__.alias("tgt")
    rows = db.execute(
        select(Link, src.c.key, src.c.title, src.c.project_id, tgt.c.key, tgt.c.title, tgt.c.project_id)
        .join(src, src.c.id == Link.source_id).join(tgt, tgt.c.id == Link.target_id)
        .where(Link.project_id == project.id, Link.suspect.is_(True), Link.deleted_at.is_(None),
               src.c.deleted_at.is_(None))
        .order_by(Link.suspect_since.desc())
    ).all()
    out = []
    for link, sk, st, _sp, tk, tt, tp in rows:
        entry = {"link_id": str(link.id), "type": link.type_key, "source": sk, "source_title": st, "target": tk,
                 "target_title": tt, "reason": link.suspect_reason,
                 "since": link.suspect_since.isoformat() if link.suspect_since else None}
        if not may_read(db, user, tp, project):  # the target is in a project the caller cannot read
            entry.update(target=redacted_ref(db, tp), target_title=None, reason=None)
        out.append(entry)
    return out


@router.get("/trace-matrix")
def trace_matrix(project_key: str, rows: str, cols: str, link_type: str | None = None,
                 user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Traceability matrix between two item types (links in either direction), cut at
    ``service.MATRIX_MAX_ROWS`` x ``service.MATRIX_MAX_COLS`` (``truncated``, ``total_rows``, ``total_cols``)."""
    project = get_project(db, project_key, user)
    for t in (rows, cols):
        items_svc.item_type(project, t)
    return service.matrix(db, project, rows, cols, link_type)
