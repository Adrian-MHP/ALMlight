"""Demo data for queries over linked items and report sums (docs/15, docs/12).

Called by ``demo.py`` after the requirements, test cases and their links exist. Two shared views and one report show
what a condition on the far end of a link answers ("requirements whose verifying test cases are ...") and what a
report can add up (the estimate of the requirements such a query selects, with the items that have none reported).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from almlight.modules.identity.models import User
from almlight.modules.items.query import parse_query
from almlight.modules.projects.models import Project
from almlight.modules.queries.models import SavedQuery
from almlight.modules.reports import service as reports
from almlight.modules.reports.schemas import ItemFilter, ReportIn, Widget

VIEWS = (
    ("Verified by an automated test", "type:system_requirement link.verifies.in:{field.method:automated}"),
    ("Verified by a test that is not ready yet", "type:system_requirement link.verifies.in:{NOT state:ready}"),
)
EFFORT_QUERIES = (
    ("Estimate of requirements with an automated test", "link.verifies.in:{field.method:automated}"),
    ("Estimate of requirements without a verifying test", "NOT link.verifies.in:*"),
)


def seed_linked_queries(db: Session, project: Project, owner: User, author: User) -> None:
    for name, text in VIEWS:
        q, conditions = parse_query(project, text)
        query = {"conditions": [c.dump() for c in conditions], **({"q": q} if q else {})}
        db.add(SavedQuery(project_id=project.id, owner_id=owner.id, name=name, shared=True, query=query))
    widgets = [
        Widget(id=f"e{i}", type="kpi", title=title, width=4, metric="sum", value_field="estimate",
               filter=ItemFilter(types=["system_requirement"], ql=ql))
        for i, (title, ql) in enumerate(EFFORT_QUERIES, 1)
    ]
    widgets.append(Widget(id="t1", type="table", title="Requirements with a test that is not ready yet", width=12,
                          filter=ItemFilter(ql="type:system_requirement link.verifies.in:{NOT state:ready}"),
                          columns=["key", "title", "state", "owner"]))
    reports.create_report(db, project, author, ReportIn(
        title="Effort by test situation", description="Sums over requirements selected by conditions on their tests",
        widgets=widgets))
