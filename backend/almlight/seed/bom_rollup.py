"""Demo data for the BOM roll-up (docs/12): masses and unit costs on the demo product's structure.

Called by ``demo.py`` after the structure exists. The numbers are made up. They show the three cases of the roll-up:
a sum of parts, an assembly whose measured mass differs from the sum of its parts (the difference is what the parts
list does not account for: wiring, shielding, adhesive), and a part without a value (the supplier has not declared it
yet), which flags the totals above it as incomplete instead of counting it as zero.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.modules.identity.models import User
from almlight.modules.items import service as items
from almlight.modules.items.models import Item
from almlight.modules.projects.models import Project

# title -> fields. An assembly's mass is the measured one. The measuring cell is left out on purpose: it is released
# (frozen) at this point of the demo and its supplier has not declared a mass yet.
VALUES: dict[str, dict[str, float]] = {
    "Smart pressure transmitter": {"mass_g": 255},
    "Signal processing": {"mass_g": 41.5},          # parts: 28.3 -> 13.2 g not accounted for
    "Electronics board": {"mass_g": 28.3, "unit_cost": 14.8},
    "Firmware": {"mass_g": 0, "unit_cost": 0.5},    # no mass, a licence cost
    "Communication unit": {"mass_g": 17.0},         # parts: 12.1 -> 4.9 g not accounted for
    "HART modem": {"mass_g": 6.2, "unit_cost": 3.9},
    "IO-Link transceiver": {"mass_g": 5.9, "unit_cost": 3.4},
    "Housing": {"mass_g": 148, "unit_cost": 6.2},
    "O-ring 12x2 FKM": {"mass_g": 1.2, "unit_cost": 0.12},
    "Cable gland M16": {"mass_g": 12.5, "unit_cost": 0.85},
    "Cable gland M20 (EMC)": {"mass_g": 14.8, "unit_cost": 1.2},
}


def seed_bom_rollup(db: Session, project: Project, actor: User) -> None:
    """Set the masses and costs of ``VALUES`` on the elements of the demo structure (by title)."""
    for title, fields in VALUES.items():
        item = db.execute(select(Item).where(Item.project_id == project.id, Item.type_key == "system_element",
                                             Item.title == title, Item.deleted_at.is_(None))).scalars().first()
        if item is not None:
            items.update_item(db, project, actor, item, items.ContentChange(fields=fields),
                              change_note="Mass and unit cost from the parts list")
