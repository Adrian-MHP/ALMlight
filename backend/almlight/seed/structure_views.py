"""Demo data for the structure views (docs/12): a manufacturing structure derived from the demo product's engineering
structure, then reorganised into two stations. One line is deliberately different (the O-ring is consumed three at a
time: scrap allowance not recorded in the engineering structure), so that the structure compare shows a finding.

Called by ``demo.py`` once the engineering structure and its quantities exist."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.modules.bom import derive
from almlight.modules.identity.models import User
from almlight.modules.items import service as items
from almlight.modules.items.models import Item
from almlight.modules.links import service as links
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project

LINK = "assembled_from"
STATIONS = (("Station 10: sensor assembly", ("Measuring cell", "O-ring 12x2 FKM", "Housing")),
            ("Station 20: electronics and firmware", ("Electronics board", "Firmware")))


def _by_title(db: Session, project: Project, title: str) -> Item | None:
    return db.execute(select(Item).where(Item.project_id == project.id, Item.title == title,
                                         Item.deleted_at.is_(None))).scalars().first()


def _line(db: Session, root: Item, child: Item) -> Link | None:
    return db.execute(select(Link).where(Link.source_id == root.id, Link.target_id == child.id,
                                         Link.type_key == LINK, Link.deleted_at.is_(None))).scalars().first()


def seed_structure_views(db: Session, project: Project, actor: User, product: Item) -> None:
    if project.model.link_type(LINK) is None or project.model.item_type("manufacturing_assembly") is None:
        return
    result = derive.run(db, project, actor, product.key, derive.DeriveIn(
        target_view="manufacturing", mode="flat", dry_run=False,
        root=derive.RootIn(type="manufacturing_assembly", title="Manufacturing structure, line A",
                           fields={"level": "product", "plant": "Plant 1, line A"})))
    root = items.get_item(db, project, result["root"]["key"])
    for number, (title, parts) in enumerate(STATIONS, start=1):
        station = items.create_item(db, project, actor, type_key="manufacturing_assembly", title=title,
                                    fields={"level": "station"}, parent=root, parent_link_type=LINK,
                                    position=float(number))
        for part_title in parts:
            part = _by_title(db, project, part_title)
            line = _line(db, root, part) if part else None
            if line is None:
                continue
            carried = dict(line.attributes or {})
            links.delete_link(db, project, actor, line)  # the line moves below the station, with its attributes
            links.create_link(db, project, actor, type_key=LINK, source=station, target=part, attributes=carried,
                              applicability=line.applicability)
    oring = _by_title(db, project, "O-ring 12x2 FKM")
    for line in db.execute(select(Link).where(Link.target_id == oring.id, Link.type_key == LINK,
                                              Link.deleted_at.is_(None))).scalars():
        links.update_link(db, project, actor, line, attributes={**line.attributes, "quantity": 3})
