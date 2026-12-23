"""Structure views: which structural link types a structure operation follows (docs/12, ADR-0046).

A model without ``semantics.bom_views`` has one implicit view over every structural link type, so a caller that names no
view gets what the engine always did. With views, the first one is the default and a name that is not a view is a
validation error (422) - never a silently empty structure."""

from __future__ import annotations

from almlight.core.errors import ValidationFailed
from almlight.modules.projects.metamodel import BomViewDef
from almlight.modules.projects.models import Project


def resolve_view(project: Project, key: str | None) -> BomViewDef:
    """The view named ``key`` of the project's model, the default view for no key; unknown -> 422."""
    key = (key or "").strip() or None
    view = project.model.bom_view(key)
    if view is None:
        raise ValidationFailed(f"'{key}' is not a structure view of this project",
                               {"views": [v.key for v in project.model.bom_views()]})
    return view


def views_out(project: Project) -> list[dict[str, object]]:
    return [{"key": v.key, "label": v.label, "links": list(v.links)} for v in project.model.bom_views()]


def link_of_view(project: Project, view: str | None, structure_link: str | None) -> str | None:
    """The structural link type a structure import writes its lines with, given ``view`` and/or ``structure_link``:
    the link type of the view when it has exactly one; a view with several needs ``structure_link`` among them."""
    if not (view or "").strip():
        return structure_link
    chosen = resolve_view(project, view)
    if structure_link:
        if structure_link not in chosen.links:
            raise ValidationFailed(f"'{structure_link}' is not a link type of the view '{chosen.key}'",
                                   {"links": list(chosen.links)})
        return structure_link
    if len(chosen.links) != 1:
        raise ValidationFailed(f"The view '{chosen.key}' has several link types: name one as structure_link",
                               {"links": list(chosen.links)})
    return chosen.links[0]
