"""The plan hierarchy: which plans (releases, iterations, milestones) lie below a plan (``part_of``).

A leaf module (it imports no router and no service of another module), so that planning, verification and the
assistant can share one definition of a plan's scope: the plan itself and everything below it.
"""

from __future__ import annotations

import uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project


def sub_plans(db: Session, project: Project) -> dict[uuid.UUID, list[uuid.UUID]]:
    """parent plan id -> child plan ids (``part_of``); children are plans of ``project``."""
    sem = project.model.semantics
    out: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    if project.model.link_type(sem.subplan_link) is None:
        return out
    rows = db.execute(select(Link.target_id, Link.source_id).join(Item, Item.id == Link.source_id)
                      .where(Link.type_key == sem.subplan_link, Link.deleted_at.is_(None), Item.deleted_at.is_(None),
                             Item.project_id == project.id)).all()
    for parent, child in rows:
        out[parent].append(child)
    return out


def descendants(tree: dict[uuid.UUID, list[uuid.UUID]], root: uuid.UUID) -> list[uuid.UUID]:
    """Every plan below ``root`` (not ``root`` itself); a cycle in the data is walked once."""
    out, stack, seen = [], list(tree.get(root, [])), {root}
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        out.append(n)
        stack.extend(tree.get(n, []))
    return out


def scope_ids(db: Session, project: Project, release_id: uuid.UUID, subreleases: bool = True, *,
              tree: dict[uuid.UUID, list[uuid.UUID]] | None = None) -> list[uuid.UUID]:
    """The ids of a plan's scope: the plan itself and, with ``subreleases``, every plan below it."""
    if not subreleases:
        return [release_id]
    tree = tree if tree is not None else sub_plans(db, project)
    return [release_id, *descendants(tree, release_id)]
