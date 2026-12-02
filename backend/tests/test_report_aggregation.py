"""Report widgets count and group in the database (0.13.1).

KPI, chart and table widgets used to load every matching item (with its rich text) and count in Python; on a project
of 15,000 imported test reports a report took half a minute and two at once exhausted the process's memory. They now
count, group, sort and cut in the database. A variant filter still needs each item's applicability, so it keeps the
item-by-item path; these tests use that path as the reference: a variant whose selection every item satisfies selects
the same items, so both paths must give the same answer.
"""

from __future__ import annotations

import pytest
from conftest import new_item


@pytest.fixture
def world(admin, project, make_user):
    p = f"/projects/{project}"
    _, owner = make_user("contributor", project, "olga")
    rows = [
        ("system_requirement", "R1", {"priority": "must", "safety_relevant": True, "estimate": 3}, None),
        ("system_requirement", "R2", {"priority": "must", "safety_relevant": False, "estimate": 2.5}, owner["id"]),
        ("system_requirement", "R3", {"priority": "could", "estimate": 3}, owner["id"]),
        ("system_requirement", "Alpha", {"priority": "wont", "safe_state": ""}, None),
        ("system_requirement", "beta", {"priority": "should", "safety_relevant": True}, None),
        ("system_element", "E1", {"perspective": "physical", "supplier": "Acme"}, None),
        ("system_element", "E2", {"supplier": "Acme"}, owner["id"]),
        ("test_case", "T1", {"method": "manual"}, None),
        ("test_case", "T2", {"method": "analysis"}, None),
    ]
    keys = []
    for type_, title, fields, owner_id in rows:
        extra = {"fields": fields}
        if owner_id:
            extra["owner_id"] = owner_id
        keys.append(new_item(admin, project, type_, title, **extra)["key"])
    # one item in a later state, so that state groups and sorts differ from creation order
    admin.post(f"{p}/items/{keys[1]}/transitions/submit", {})
    # a variant whose selection satisfies every item (none has an applicability expression)
    variant = new_item(admin, project, "variant", "Everything", fields={"selection": ["ANY"]})
    return {"p": p, "keys": keys, "variant": variant["key"]}


def preview(admin, p, widget):
    out = admin.post(f"{p}/reports/preview-widget", {"id": "w", **widget})
    assert out["ok"], out
    return out


def both(admin, world, widget):
    """The widget evaluated in the database and item by item (through the all-including variant)."""
    sql = preview(admin, world["p"], widget)
    flt = {**widget.get("filter", {}), "variant": world["variant"]}
    py = preview(admin, world["p"], {**widget, "filter": flt})
    return sql, py


@pytest.mark.parametrize("group_by,stack_by", [
    ("state", None), ("type", "state"), ("category", None), ("owner", None),
    ("field:priority", None),          # enum: option labels
    ("field:safety_relevant", None),   # boolean, also unset
    ("field:estimate", None),          # integer and decimal numbers in one field
    ("field:supplier", "field:priority"),
    ("type", "field:priority"),
])
def test_chart_groups_in_the_database_like_item_by_item(admin, world, group_by, stack_by):
    widget = {"type": "chart", "group_by": group_by, **({"stack_by": stack_by} if stack_by else {})}
    sql, py = both(admin, world, widget)
    assert sql["total"] == py["total"] == 10
    assert sql["groups"] == py["groups"]
    assert sql["stacks"] == py["stacks"]


def test_chart_labels_counts_and_order(admin, world):
    out = preview(admin, world["p"], {"type": "chart", "group_by": "field:priority",
                                      "filter": {"types": ["system_requirement"]}})
    assert [(g["key"], g["label"], g["total"]) for g in out["groups"]] == [
        ("must", "Must", 2), ("could", "Could", 1), ("should", "Should", 1), ("wont", "Wont", 1)]
    flags = preview(admin, world["p"], {"type": "chart", "group_by": "field:safety_relevant",
                                        "filter": {"types": ["system_requirement"]}})
    # the template defaults the flag to false, so items created without it hold false
    assert {(g["key"], g["label"], g["total"]) for g in flags["groups"]} == {("true", "Yes", 2), ("false", "No", 3)}
    numbers = preview(admin, world["p"], {"type": "chart", "group_by": "field:estimate",
                                          "filter": {"types": ["system_requirement"]}})
    assert {(g["key"], g["total"]) for g in numbers["groups"]} == {("3.0", 2), ("2.5", 1), ("-", 2)}  # stored as float


def test_stack_segments_follow_the_enum_option_order(admin, world):
    out = preview(admin, world["p"], {"type": "chart", "group_by": "type", "stack_by": "field:priority",
                                      "filter": {"types": ["system_requirement"]}})
    # the template declares must, should, could, wont: the stacks keep that order whatever the counts
    assert [s["key"] for s in out["stacks"]] == ["must", "should", "could", "wont"]


def test_kpi_counts_in_the_database(admin, world):
    count = preview(admin, world["p"], {"type": "kpi", "filter": {"types": ["system_requirement"]}})
    assert count["value"] == 5
    pct = preview(admin, world["p"], {"type": "kpi", "metric": "percent", "filter": {"types": ["system_requirement"]},
                                      "percent_of": {"fields": {"priority": "must"}}})
    assert (pct["value"], pct["numerator"], pct["denominator"]) == (40, 2, 5)
    sql, py = both(admin, world, {"type": "kpi", "metric": "percent", "filter": {"types": ["system_requirement"]},
                                  "percent_of": {"fields": {"safety_relevant": "true"}}})
    assert (sql["value"], sql["numerator"], sql["denominator"]) == (py["value"], py["numerator"], py["denominator"])
    empty = preview(admin, world["p"], {"type": "kpi", "metric": "percent", "filter": {"types": ["risk"]}})
    assert (empty["value"], empty["denominator"]) == (0, 0)


@pytest.mark.parametrize("sort", ["key", "title", "-updated", "updated", "state", "no-such-sort"])
def test_table_sorts_and_cuts_in_the_database_like_item_by_item(admin, world, sort):
    widget = {"type": "table", "sort": sort, "limit": 4,
              "columns": ["key", "title", "type", "state", "owner", "field:priority", "field:safety_relevant"]}
    sql, py = both(admin, world, widget)
    assert sql["total"] == py["total"] == 10
    assert len(sql["rows"]) == 4
    assert sql["rows"] == py["rows"]


def test_table_title_sort_is_case_insensitive(admin, world):
    out = preview(admin, world["p"], {"type": "table", "sort": "title", "limit": 3, "columns": ["title"],
                                      "filter": {"types": ["system_requirement"]}})
    assert [r["title"] for r in out["rows"]] == ["Alpha", "beta", "R1"]


def test_a_variant_filter_still_applies_applicability(admin, world):
    p = world["p"]
    new_item(admin, "PX", "system_requirement", "Only for HART", applicability="OUT_HART")
    plain = preview(admin, p, {"type": "kpi", "filter": {"types": ["system_requirement"]}})
    scoped = preview(admin, p, {"type": "kpi", "filter": {"types": ["system_requirement"], "variant": world["variant"]}})
    assert (plain["value"], scoped["value"]) == (6, 5)


# --- refusals --------------------------------------------------------------------------------------------------------


def test_unknown_grouping_is_refused_without_reading_items(admin, world):
    out = admin.post(f"{world['p']}/reports/preview-widget", {"id": "w", "type": "chart", "group_by": "colour"})
    assert out["ok"] is False and "Unknown grouping 'colour'" in out["error"]
    out = admin.post(f"{world['p']}/reports/preview-widget", {"id": "w", "type": "chart", "group_by": "field:"})
    assert out["ok"] is False and "Unknown grouping" in out["error"]
    out = admin.post(f"{world['p']}/reports/preview-widget",
                     {"id": "w", "type": "chart", "group_by": "type", "stack_by": "nope"})
    assert out["ok"] is False and "Unknown grouping 'nope'" in out["error"]


def test_unknown_type_and_column_are_still_refused(admin, world):
    out = admin.post(f"{world['p']}/reports/preview-widget", {"id": "w", "type": "kpi", "filter": {"types": ["nope"]}})
    assert out["ok"] is False
    out = admin.post(f"{world['p']}/reports/preview-widget", {"id": "w", "type": "table", "columns": ["colour"]})
    assert out["ok"] is False and "Unknown column 'colour'" in out["error"]


def test_counts_stay_inside_the_project(admin, world, make_user):
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    for i in range(3):
        new_item(admin, "PY", "system_requirement", f"Other {i}", fields={"priority": "must"})
    out = preview(admin, world["p"], {"type": "kpi", "filter": {"types": ["system_requirement"],
                                                                 "fields": {"priority": "must"}}})
    assert out["value"] == 2
    chart = preview(admin, world["p"], {"type": "chart", "group_by": "field:priority",
                                        "filter": {"types": ["system_requirement"]}})
    assert chart["total"] == 5


def test_a_reader_without_access_gets_nothing(world, make_user):
    outsider, _ = make_user()
    outsider.post(f"{world['p']}/reports/preview-widget", {"id": "w", "type": "kpi"}, expect=404)
