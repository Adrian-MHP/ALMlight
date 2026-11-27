"""Project-level authorisation.

Roles are ordered: viewer < contributor < reviewer < manager. System administrators act
as managers in every project. Access comes from membership, or from the project's ``open_role`` that every
signed-in user holds (example projects, company-wide read access).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import ColumnElement, event, or_, select, true
from sqlalchemy.orm import Session

from almlight.core.errors import Forbidden, NotFound
from almlight.modules.identity.models import User
from almlight.modules.projects.metamodel import ROLE_RANK
from almlight.modules.projects.models import Project, ProjectMember


def best_role(*roles: str | None) -> str | None:
    """The highest of the given roles (None = no role)."""
    held = [r for r in roles if r]
    return max(held, key=lambda r: ROLE_RANK[r]) if held else None


def readable(user: User) -> ColumnElement[bool]:
    """SQL condition for the projects a user can open: a member, or the project is open to every signed-in user."""
    return or_(Project.open_role.is_not(None),
               Project.id.in_(select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)))


class SystemReader:
    """The reader for work nothing of which is shown to a person: it reads every project. Anything a user sees or
    receives is computed *for that user* (a stored baseline or a test-run selection is made by its creator, not by the
    system), so this sentinel is for internal computations only."""

    id = None
    is_admin = True
    is_active = True

    def __repr__(self) -> str:
        return "SYSTEM_READER"


SYSTEM_READER = SystemReader()
Viewer = User | SystemReader | None  # None: nobody (a job without a user) — reads no project but its own


def readable_project_ids(db: Session, viewer: Viewer) -> frozenset[uuid.UUID]:
    """The ids of the projects ``viewer`` can open — the same rules as :func:`get_project` (system administrator,
    member, or a project open to every signed-in user), computed once per request (the session) and user; a disabled
    user reads nothing.

    This is the one answer to "may this person see the other end of a cross-project link?" (docs/04, docs/09). No user
    (a background job) reads no project: fail closed. The cache is dropped whenever a membership, a project or a user
    is flushed (see :func:`_drop_access_caches`)."""
    if viewer is None or not viewer.is_active:
        return frozenset()
    cache: dict = db.info.setdefault("readable_cache", {})
    key = "*" if viewer is SYSTEM_READER else viewer.id
    if key not in cache:
        stmt = select(Project.id)
        if not viewer.is_admin:
            stmt = stmt.where(readable(viewer))  # type: ignore[arg-type]
        cache[key] = frozenset(db.execute(stmt).scalars())
    return cache[key]


def may_read(db: Session, viewer: Viewer, project_id: uuid.UUID, home: Project | None = None) -> bool:
    """``viewer`` can read the project with this id. The ``home`` project (the one being read, already checked by
    :func:`get_project`) always counts, so a caller without a user still sees the project's own items."""
    if viewer is SYSTEM_READER or (home is not None and project_id == home.id):
        return True
    return project_id in readable_project_ids(db, viewer)


@event.listens_for(Session, "after_flush")
def _drop_access_caches(session: Session, _ctx: Any) -> None:
    """A membership, project (open role) or user (disabled) written in this transaction changes who may read what:
    the answers cached before the flush are dropped, so a read between the change and the commit cannot see them."""
    if any(isinstance(o, (ProjectMember, Project, User)) for o in (*session.new, *session.dirty, *session.deleted)):
        session.info.pop("readable_cache", None)
        session.info.pop("role_cache", None)


def readable_pairs(db: Session, user_ids: Iterable[uuid.UUID], project_ids: Iterable[uuid.UUID]
                   ) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Which of these people can read which of these projects, in ONE query (the rules of :func:`readable_project_ids`:
    an active administrator, a member, or a project open to every signed-in user): ``{(user id, project id)}``."""
    users, projects = set(user_ids), set(project_ids)
    if not users or not projects:
        return set()
    member = select(ProjectMember.user_id).where(ProjectMember.user_id == User.id,
                                                 ProjectMember.project_id == Project.id).exists()
    rows = db.execute(select(User.id, Project.id).select_from(User).join(Project, true())
                      .where(User.id.in_(users), Project.id.in_(projects), User.is_active.is_(True),
                             or_(User.is_admin.is_(True), Project.open_role.is_not(None), member))).all()
    return {(u, p) for u, p in rows}


@event.listens_for(Session, "after_soft_rollback")
def _drop_access_caches_on_rollback(session: Session, _previous: Any) -> None:
    """A rolled-back transaction (or savepoint) takes its membership, open-role and user changes with it: what was read
    while they were in place must not outlive them."""
    session.info.pop("readable_cache", None)
    session.info.pop("role_cache", None)


def projects_of(db: Session, item_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """Item id -> id of the project it lies in, one query (deleted items included)."""
    from almlight.modules.items.models import Item

    ids = set(item_ids)
    return dict(db.execute(select(Item.id, Item.project_id).where(Item.id.in_(ids))).all()) if ids else {}


def redacted_text(project_key: str) -> str:
    """The one wording for an item the reader may not see, in a message: "an item in project X"."""
    return f"an item in project {project_key}"


def redacted_label(db: Session, project_id: uuid.UUID) -> str:
    """:func:`redacted_text` for the project with this id."""
    return redacted_text(project_keys(db, [project_id]).get(project_id, ""))


def redacted_name(db: Session, viewer: Viewer, item: Any, home: Project | None = None) -> str:
    """An item's key for a message to ``viewer``; an item they cannot read is only :func:`redacted_label`."""
    return item.key if may_read(db, viewer, item.project_id, home) else redacted_label(db, item.project_id)


def project_keys(db: Session, project_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Project id -> key (cached per session); only for naming a redacted far end."""
    cache: dict = db.info.setdefault("project_key_cache", {})
    missing = {p for p in project_ids if p not in cache}
    if missing:
        cache.update(db.execute(select(Project.id, Project.key).where(Project.id.in_(missing))).all())
    return {p: cache[p] for p in project_ids if p in cache}


def redacted_ref(db: Session, project_id: uuid.UUID) -> dict[str, Any]:
    """What a client gets for the other end of a link in a project it cannot read: the project's key and nothing about
    the item (no key, title, fields, state, result)."""
    return {"project": project_keys(db, [project_id]).get(project_id, ""), "redacted": True}


def project_role(db: Session, project: Project, user: User | None) -> str | None:
    if user is None:
        return None
    if user.is_admin:
        return "manager"
    cache: dict = db.info.setdefault("role_cache", {})
    key = (project.id, user.id)
    if key not in cache:
        member = db.execute(
            select(ProjectMember.role).where(ProjectMember.project_id == project.id, ProjectMember.user_id == user.id)
        ).scalar()
        cache[key] = best_role(member, project.open_role)  # membership and the open role: the higher one counts
    return cache[key]


def has_role(db: Session, project: Project, user: User | None, min_role: str) -> bool:
    role = project_role(db, project, user)
    return role is not None and ROLE_RANK[role] >= ROLE_RANK[min_role]


def require_role(db: Session, project: Project, user: User | None, min_role: str) -> str:
    role = project_role(db, project, user)
    if role is None:
        # Do not reveal that the project exists.
        raise NotFound(f"Project '{project.key}' not found")
    if ROLE_RANK[role] < ROLE_RANK[min_role]:
        raise Forbidden(f"This action needs the '{min_role}' role in project {project.key}", {"role": role})
    return role


def get_project(db: Session, key: str, user: User | None, min_role: str = "viewer") -> Project:
    project = db.execute(select(Project).where(Project.key == key.upper())).scalar_one_or_none()
    if project is None:
        raise NotFound(f"Project '{key}' not found")
    require_role(db, project, user, min_role)
    return project
