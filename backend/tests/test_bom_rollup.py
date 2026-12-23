"""BOM roll-up of numeric fields and model-driven BOM columns (mass, cost or power summed over a structure, an
assembly's measured value next to the sum of its parts, missing values flagged and never counted as zero, a hidden line
that contributes nothing, and the columns the model chooses (docs/12, docs/07)."""

from __future__ import annotations

import csv
import io

import pytest
from openpyxl import load_workbook

from tests.conftest import new_item

SECRET_MASS = 987.654  # the mass of an element of a project the reader cannot see: a leak shows as this number


def link(api, project, source, target, qty=None, **attrs):
    attributes = {**({"quantity": qty} if qty is not None else {}), **attrs}
    return api.post(f"/projects/{project}/links", {"type": "contains", "source": source, "target": target,
                                                   "attributes": attributes}, expect=201)


def element(api, project, title, mass=None, cost=None, level="component"):
    fields = {"level": level}
    if mass is not None:
        fields["mass_g"] = mass
    if cost is not None:
        fields["unit_cost"] = cost
    return new_item(api, project, "system_element", title, fields=fields)["key"]


def bom(api, project, key, **query):
    q = "?" + "&".join(f"{k}={v}" for k, v in query.items()) if query else ""
    return api.get(f"/projects/{project}/items/{key}/bom{q}")


def by_title(res):
    return {r["title"]: r for r in res["rows"] if not r.get("redacted")}


def tree(c, project):
    """top -(2)-> A -(3)-> B -(4)-> C(1.5 g, 2 EUR), A -(1)-> D(10 g, 1 EUR), top -(5)-> E(0.5 g, 0.1 EUR)."""
    top = element(c, project, "Top", level="product")
    a = element(c, project, "Assembly A", level="module")
    b = element(c, project, "Assembly B", level="module")
    parts = {
        "c": element(c, project, "Part C", 1.5, 2),
        "d": element(c, project, "Part D", 10, 1),
        "e": element(c, project, "Part E", 0.5, 0.1),
    }
    link(c, project, top, a, 2)
    link(c, project, a, b, 3)
    link(c, project, b, parts["c"], 4)
    link(c, project, a, parts["d"], 1)
    link(c, project, top, parts["e"], 5, effective_to="2026-06-30")
    return {"top": top, "a": a, "b": b, **parts}


def set_semantics(manager, project, **semantics):
    cfg = manager.get(f"/projects/{project}/config")["config"]
    cfg["semantics"].update(semantics)
    return manager.put(f"/projects/{project}/config", {"config": cfg})


# --- the roll-up -----------------------------------------------------------------------------------------------------


def test_three_levels_with_quantities_match_a_hand_calculation(team, project):
    c = team["contributor"]
    t = tree(c, project)
    res = bom(c, project, t["top"])
    rows = by_title(res)
    # B = 4 x 1.5 = 6; A = 3 x 6 + 1 x 10 = 28; top = 2 x 28 + 5 x 0.5 = 58.5 (per piece of each line)
    assert rows["Assembly B"]["rollup"]["mass_g"] == {"own": None, "total": 6, "children_sum": 6, "delta": None,
                                                       "incomplete": False, "hidden_lines": 0}
    assert rows["Assembly A"]["rollup"]["mass_g"]["total"] == 28
    assert rows["Part C"]["rollup"]["mass_g"] == {"own": 1.5, "total": 1.5, "children_sum": None, "delta": None,
                                                   "incomplete": False, "hidden_lines": 0}
    assert res["totals"]["mass_g"] == {"value": 58.5, "incomplete_lines": 0, "hidden_lines": 0}
    # cost is a second roll-up over the same structure: 2 x (3 x (4 x 2) + 1) + 5 x 0.1 = 50.5
    assert res["totals"]["unit_cost"]["value"] == 50.5
    assert rows["Part C"]["total_quantity"] == 24  # the quantity roll-up is as it was


def test_an_assembly_with_a_measured_value_shows_the_difference_to_the_sum(team, project):
    c = team["contributor"]
    t = tree(c, project)
    c.patch(f"/projects/{project}/items/{t['b']}", {"fields": {"mass_g": 7.25}})
    res = bom(c, project, t["top"])
    b = by_title(res)["Assembly B"]["rollup"]["mass_g"]
    assert b == {"own": 7.25, "total": 6, "children_sum": 6, "delta": 1.25, "incomplete": False, "hidden_lines": 0}
    assert res["totals"]["mass_g"]["value"] == 58.5  # the measured value never replaces the sum of the parts
    # a measured value below the sum is a negative delta; a measured part without parts is just a leaf
    c.patch(f"/projects/{project}/items/{t['b']}", {"fields": {"mass_g": 5}})
    assert by_title(bom(c, project, t["top"]))["Assembly B"]["rollup"]["mass_g"]["delta"] == -1


def test_the_effectivity_date_changes_the_totals(team, project):
    c = team["contributor"]
    t = tree(c, project)
    assert bom(c, project, t["top"])["totals"]["mass_g"]["value"] == 58.5
    later = bom(c, project, t["top"], effective="2026-12-01")  # part E is only effective until 2026-06-30
    assert later["totals"]["mass_g"]["value"] == 56 and "Part E" not in by_title(later)
    assert bom(c, project, t["top"], effective="2026-03-01")["totals"]["mass_g"]["value"] == 58.5


def test_a_missing_value_is_incomplete_and_never_zero(team, project):
    c = team["contributor"]
    top = element(c, project, "Top", level="product")
    asm = element(c, project, "Assembly", 99, level="module")
    known = element(c, project, "Known", 2)
    unknown = element(c, project, "Unknown")  # no mass
    zero = element(c, project, "Weightless", 0)  # an explicit zero is a value
    link(c, project, top, asm, 1)
    link(c, project, asm, known, 3)
    link(c, project, asm, unknown, 2)
    link(c, project, asm, zero, 1)
    res = bom(c, project, top)
    rows = by_title(res)
    assert rows["Unknown"]["rollup"]["mass_g"]["total"] is None and rows["Unknown"]["rollup"]["mass_g"]["incomplete"]
    assert rows["Weightless"]["rollup"]["mass_g"] == {"own": 0, "total": 0, "children_sum": None, "delta": None,
                                                       "incomplete": False, "hidden_lines": 0}
    a = rows["Assembly"]["rollup"]["mass_g"]
    # the sum is of what is known (3 x 2), flagged; the measured 99 g is shown but no delta is made from a partial sum
    assert a["own"] == 99 and a["total"] == 6 and a["incomplete"] is True and a["delta"] is None
    assert res["totals"]["mass_g"] == {"value": 6, "incomplete_lines": 1, "hidden_lines": 0}
    # nothing known at all: no total, not 0
    only = element(c, project, "Only unknown")
    top2 = element(c, project, "Top 2", level="product")
    link(c, project, top2, only, 1)
    assert bom(c, project, top2)["totals"]["mass_g"] == {"value": None, "incomplete_lines": 1, "hidden_lines": 0}


def test_a_structure_without_lines_has_empty_totals(team, project):
    c = team["contributor"]
    top = element(c, project, "Lonely", level="product")
    res = bom(c, project, top)
    assert res["rows"] == [] and res["totals"]["mass_g"] == {"value": None, "incomplete_lines": 0, "hidden_lines": 0}


def test_a_shared_part_counts_on_every_line(team, project):
    c = team["contributor"]
    top = element(c, project, "Top", level="product")
    left = element(c, project, "Left", level="module")
    right = element(c, project, "Right", level="module")
    screw = element(c, project, "Screw", 2)
    link(c, project, top, left, 1)
    link(c, project, top, right, 1)
    link(c, project, left, screw, 4)
    link(c, project, right, screw, 6)
    assert bom(c, project, top)["totals"]["mass_g"]["value"] == 20


# --- the columns -----------------------------------------------------------------------------------------------------


def test_the_columns_come_from_the_model(team, project):
    c, m = team["contributor"], team["manager"]
    t = tree(c, project)
    c.patch(f"/projects/{project}/items/{t['c']}", {"fields": {"supplier": "Acme", "part_number": "C-1"}})
    res = bom(c, project, t["top"])
    assert [(x["key"], x["label"], x["type"], x["unit"], x["rollup"]) for x in res["columns"]] == [
        ("part_number", "Part number", "string", None, False), ("supplier", "Supplier", "string", None, False),
        ("mass_g", "Mass [g]", "number", "g", True), ("unit_cost", "Unit cost [€]", "number", "€", True)]
    assert by_title(res)["Part C"]["fields"] == {"part_number": "C-1", "supplier": "Acme", "mass_g": 1.5,
                                                 "unit_cost": 2}
    # the model chooses: two other columns, and a summed field that is not a column is still shown
    set_semantics(m, project, bom_columns=["supplier", "estimate"], bom_rollup_fields=["mass_g"])
    res = bom(c, project, t["top"])
    assert [x["key"] for x in res["columns"]] == ["supplier", "estimate", "mass_g"]
    assert by_title(res)["Part C"]["fields"] == {"supplier": "Acme", "estimate": None, "mass_g": 1.5}
    assert list(res["totals"]) == ["mass_g"]


def test_a_project_without_the_binding_behaves_as_before(team, project):
    c, m = team["contributor"], team["manager"]
    t = tree(c, project)
    c.patch(f"/projects/{project}/items/{t['c']}", {"fields": {"supplier": "Acme", "part_number": "C-1"}})
    set_semantics(m, project, bom_columns=["part_number", "supplier"], bom_rollup_fields=[])
    res = bom(c, project, t["top"])
    assert res["totals"] == {} and [x["key"] for x in res["columns"]] == ["part_number", "supplier"]
    assert all(r["rollup"] == {} for r in res["rows"])
    row = by_title(res)["Part C"]
    assert row["part_number"] == "C-1" and row["supplier"] == "Acme" and row["total_quantity"] == 24
    assert {k["key"]: k["total_quantity"] for k in res["leaf_totals"]}  # the leaf totals are unchanged
    text = c.get(f"/projects/{project}/items/{t['top']}/bom.csv").content.decode("utf-8-sig")
    assert text.splitlines()[0] == ("level,key,type,title,line.find_number,line.quantity,line.unit,"
                                    "line.effective_from,line.effective_to,line.applicability,type_label,version,"
                                    "state,total_quantity,part_number,supplier,project,path")


def test_a_model_that_never_heard_of_the_binding_loads_as_before(team, project):
    """A project saved before the keys existed has neither of them in its stored model."""
    m = team["manager"]
    cfg = m.get(f"/projects/{project}/config")["config"]
    for key in ("bom_columns", "bom_rollup_fields"):
        cfg["semantics"].pop(key)
    m.put(f"/projects/{project}/config", {"config": cfg})
    c = team["contributor"]
    t = tree(c, project)
    res = bom(c, project, t["top"])
    assert res["totals"] == {} and [x["key"] for x in res["columns"]] == ["part_number", "supplier"]


# --- the export ------------------------------------------------------------------------------------------------------


def upload(api, project, content, parent, name="bom.csv", dry=True):
    return api.post(f"/projects/{project}/import", files={"file": (name, io.BytesIO(content), "text/csv")},
                    data={"dry_run": "true" if dry else "false", "parent": parent}, expect=200)


def test_the_export_carries_the_columns_and_totals_and_reads_back_unchanged(team, project):
    c = team["contributor"]
    t = tree(c, project)
    c.patch(f"/projects/{project}/items/{t['b']}", {"fields": {"mass_g": 7.25}})
    c.patch(f"/projects/{project}/items/{t['d']}", {"fields": {"supplier": "Acme", "part_number": "D-9"}})
    base = f"/projects/{project}/items/{t['top']}"
    raw = c.get(f"{base}/bom.csv").content
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    head = rows[0]
    assert head[:4] == ["level", "key", "type", "title"]
    assert head[head.index("total_quantity") + 1:] == [
        "part_number", "supplier", "mass_g", "unit_cost", "project", "path", "rollup.mass_g", "rollup.mass_g.delta",
        "rollup.mass_g.incomplete", "rollup.unit_cost", "rollup.unit_cost.delta", "rollup.unit_cost.incomplete"]
    table = {r[3]: dict(zip(head, r, strict=True)) for r in rows[1:]}
    assert table["Part D"]["mass_g"] == "10" and table["Part D"]["supplier"] == "Acme"
    assert table["Assembly B"]["mass_g"] == "7.25" and table["Assembly B"]["rollup.mass_g"] == "6"
    assert table["Assembly B"]["rollup.mass_g.delta"] == "1.25" and table["Assembly A"]["rollup.mass_g"] == "28"
    # the import reads the file back as it is: same items, same lines, same field values
    res = upload(c, project, raw, t["top"])
    assert res["summary"] == {"unchanged": 5} and not [r for r in res["results"] if r["action"] == "error"], res
    xlsx = c.get(f"{base}/bom.xlsx").content
    res = upload(c, project, xlsx, t["top"], name="bom.xlsx")
    assert res["summary"] == {"unchanged": 5}, res
    # the totals of the structure are a sheet of their own, after the table the import reads
    wb = load_workbook(io.BytesIO(xlsx))
    assert wb.sheetnames == ["BOM", "Totals"]
    totals = {r[1]: r for r in wb["Totals"].iter_rows(min_row=2, values_only=True)}
    assert totals["mass_g"] == ("Mass [g]", "mass_g", 58.5, 0, 0)
    assert totals["unit_cost"][2] == 50.5


def test_a_field_value_that_looks_like_a_formula_is_escaped_in_the_export(team, project):
    c = team["contributor"]
    t = tree(c, project)
    c.patch(f"/projects/{project}/items/{t['c']}", {"fields": {"supplier": "=HYPERLINK(\"http://x\")"}})
    text = c.get(f"/projects/{project}/items/{t['top']}/bom.csv").content.decode("utf-8-sig")
    assert "'=HYPERLINK" in text and ',=HYPERLINK' not in text
    xlsx = load_workbook(io.BytesIO(c.get(f"/projects/{project}/items/{t['top']}/bom.xlsx").content))["BOM"]
    cells = [cell.value for row in xlsx.iter_rows() for cell in row if isinstance(cell.value, str)]
    assert any(v.startswith("'=HYPERLINK") for v in cells) and not any(v.startswith("=") for v in cells)


def test_an_import_of_new_masses_updates_the_items_and_the_roll_up_follows(team, project):
    c = team["contributor"]
    t = tree(c, project)
    raw = c.get(f"/projects/{project}/items/{t['top']}/bom.csv").content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(raw)))
    mass = rows[0].index("mass_g")
    for r in rows[1:]:
        if r[3] == "Part D":
            r[mass] = "12"
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    res = upload(c, project, out.getvalue().encode(), t["top"], dry=False)
    assert res["summary"] == {"updated": 1, "unchanged": 4}, res
    assert bom(c, project, t["top"])["totals"]["mass_g"]["value"] == 62.5  # 2 x (18 + 12) + 2.5


# --- a hidden line contributes nothing -------------------------------------------------------------------------------


@pytest.fixture
def two_projects(admin, make_user):
    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    w = {"admin": admin}
    w["a_only"], _ = make_user("contributor", "AAA", "ann")
    w["both"], bob = make_user("contributor", "AAA", "bob")
    admin.put("/projects/BBB/members", {"user_id": bob["id"], "role": "viewer"})
    w["top"] = element(admin, "AAA", "Alpha product", level="product")
    own = element(admin, "AAA", "Alpha part", 10, 1)
    other = new_item(admin, "BBB", "system_element", "Beta part", fields={"level": "component",
                                                                      "mass_g": SECRET_MASS, "unit_cost": 5})["key"]
    sub = new_item(admin, "BBB", "system_element", "Beta assembly", fields={"level": "module"})["key"]
    deep = new_item(admin, "BBB", "system_element", "Beta deep part", fields={"level": "component",
                                                                         "mass_g": 3.5})["key"]
    admin.post("/projects/BBB/links", {"type": "contains", "source": sub, "target": deep,
                                       "attributes": {"quantity": 1}}, expect=201)
    link(admin, "AAA", w["top"], own, 2)
    link(admin, "AAA", w["top"], f"BBB:{other}", 3)
    link(admin, "AAA", w["top"], f"BBB:{sub}", 1)
    return w


def test_a_hidden_line_contributes_nothing_and_is_only_counted(two_projects):
    w = two_projects
    seen = bom(w["a_only"], "AAA", w["top"])
    assert SECRET_MASS == 987.654 and "987" not in str(seen) and "Beta" not in str(seen)
    # the visible total is the sum of the visible lines: 2 x 10 g - the two hidden lines are only counted
    assert seen["totals"]["mass_g"] == {"value": 20, "incomplete_lines": 0, "hidden_lines": 2}
    assert seen["totals"]["unit_cost"]["value"] == 2
    visible = [r for r in seen["rows"] if not r.get("redacted")]
    assert sum(r["rollup"]["mass_g"]["total"] * r["quantity"] for r in visible if r["level"] == 1) == 20
    hidden = [r for r in seen["rows"] if r.get("redacted")]
    assert len(hidden) == 2 and all(set(r) == {"project", "redacted", "level", "quantity", "unit", "find_number",
                                              "total_quantity", "link_id", "has_children"} for r in hidden)
    for fmt in ("csv", "xlsx"):
        out = w["a_only"].c.get(f"/api/v1/projects/AAA/items/{w['top']}/bom.{fmt}").content
        assert b"987" not in out and b"Beta" not in out
    wb = load_workbook(io.BytesIO(w["a_only"].c.get(f"/api/v1/projects/AAA/items/{w['top']}/bom.xlsx").content))
    assert list(wb["Totals"].iter_rows(min_row=2, values_only=True))[0][2:] == (20, 0, 2)
    # a reader who may see the other project gets the whole sum: 20 + 3 x 987.654 + 3.5
    full = bom(w["both"], "AAA", w["top"])
    assert full["totals"]["mass_g"] == {"value": 2986.462, "incomplete_lines": 0, "hidden_lines": 0}
    assert any(r.get("title") == "Beta part" for r in full["rows"])


def test_a_hidden_line_below_an_assembly_makes_the_assembly_partial(two_projects, admin, make_user):
    w = two_projects
    mid = element(admin, "AAA", "Alpha module", 50, level="module")
    link(admin, "AAA", w["top"], mid, 1)
    hidden = new_item(admin, "BBB", "system_element", "Beta secret", fields={"level": "component",
                                                                         "mass_g": SECRET_MASS})["key"]
    link(admin, "AAA", mid, f"BBB:{hidden}", 1)
    seen = bom(w["a_only"], "AAA", w["top"])
    row = by_title(seen)["Alpha module"]["rollup"]["mass_g"]
    # the measured 50 g is shown, the sum of the visible parts is nothing: no total, no delta from a partial sum
    assert row == {"own": 50, "total": None, "children_sum": None, "delta": None, "incomplete": True,
                   "hidden_lines": 1}


# --- the model refuses what cannot be summed or shown ----------------------------------------------------------------


@pytest.mark.parametrize("semantics, needle", [
    ({"bom_rollup_fields": ["supplier"]}, "not a number"),             # text
    ({"bom_rollup_fields": ["level"]}, "not a number"),                # enum
    ({"bom_rollup_fields": ["mass_gg"]}, "no item type has a field 'mass_gg'"),
    ({"bom_rollup_fields": ["mass_g", "mass_g"]}, "named twice"),
    ({"bom_rollup_fields": [f"f{i}" for i in range(7)]}, "at most 6"),
    ({"bom_columns": ["no_such_field"]}, "no item type has a field 'no_such_field'"),
    ({"bom_columns": ["part_number", "bogus"]}, "no item type has a field 'bogus'"),
    ({"bom_columns": ["level"]}, "column of the BOM file itself"),
    ({"bom_columns": ["state"]}, "column of the BOM file itself"),
    ({"bom_columns": ["test_steps"]}, "does not fit a table cell"),
    ({"bom_columns": ["supplier", "supplier"]}, "named twice"),
])
def test_a_model_with_a_bad_bom_binding_is_refused_on_save(team, project, semantics, needle):
    m = team["manager"]
    cfg = m.get(f"/projects/{project}/config")["config"]
    before = cfg["semantics"]["bom_rollup_fields"]
    cfg["semantics"].update(semantics)
    res = m.put(f"/projects/{project}/config", {"config": cfg}, expect=422)
    assert needle in str(res), res
    after = m.get(f"/projects/{project}/config")["config"]["semantics"]["bom_rollup_fields"]
    assert after == before  # nothing was saved


def test_the_shipped_default_columns_are_kept_for_a_model_without_those_fields(team, project):
    """The default is today's behaviour: a model that has no `supplier` field still saves (the BOM leaves it out)."""
    m = team["manager"]
    cfg = m.get(f"/projects/{project}/config")["config"]
    for t in cfg["item_types"]:
        t["fields"] = [f for f in t["fields"] if f["key"] not in ("part_number", "supplier")]
    cfg["semantics"].update(bom_columns=["part_number", "supplier"], bom_rollup_fields=["mass_g"])
    m.put(f"/projects/{project}/config", {"config": cfg})
    c = team["contributor"]
    t = tree(c, project)
    assert [x["key"] for x in bom(c, project, t["top"])["columns"]] == ["mass_g"]


# --- who may do what -------------------------------------------------------------------------------------------------


def test_a_reader_can_read_the_roll_up_but_not_write(team, project):
    c, v, m = team["contributor"], team["viewer"], team["manager"]
    t = tree(c, project)
    res = bom(v, project, t["top"])
    assert res["totals"]["mass_g"]["value"] == 58.5
    v.get(f"/projects/{project}/items/{t['top']}/bom.csv")
    v.patch(f"/projects/{project}/items/{t['c']}", {"fields": {"mass_g": 1000}}, expect=403)
    cfg = v.get(f"/projects/{project}/config")["config"]
    cfg["semantics"]["bom_rollup_fields"] = []
    v.put(f"/projects/{project}/config", {"config": cfg}, expect=403)
    c.put(f"/projects/{project}/config", {"config": cfg}, expect=403)  # the model is the manager's
    assert bom(m, project, t["top"])["totals"]["mass_g"]["value"] == 58.5
    assert bom(v, project, t["top"])["totals"]["mass_g"]["value"] == 58.5  # nothing changed


def test_a_value_below_zero_or_text_is_refused_in_the_field(team, project):
    c = team["contributor"]
    top = element(c, project, "Top", level="product")
    c.patch(f"/projects/{project}/items/{top}", {"fields": {"mass_g": -1}}, expect=422)
    c.patch(f"/projects/{project}/items/{top}", {"fields": {"mass_g": "heavy"}}, expect=422)


# --- the demo --------------------------------------------------------------------------------------------------------


def test_the_demo_structure_shows_a_delta_and_an_incomplete_line(db, admin):
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    product = admin.get("/projects/DEMO/items?q=Smart%20pressure%20transmitter")["items"][0]["key"]
    res = admin.get(f"/projects/DEMO/items/{product}/bom")
    rows = {r["title"]: r for r in res["rows"]}
    proc = rows["Signal processing"]["rollup"]["mass_g"]
    assert proc["own"] == 41.5 and proc["children_sum"] == 28.3 and proc["delta"] == 13.2 and not proc["incomplete"]
    cell = rows["Measuring cell"]["rollup"]["mass_g"]
    assert cell["own"] is None and cell["incomplete"] is True  # the released cell has no mass declared yet
    assert res["totals"]["mass_g"]["incomplete_lines"] == 1 and res["totals"]["mass_g"]["value"] > 0
    assert [c["key"] for c in res["columns"]] == ["part_number", "supplier", "mass_g", "unit_cost"]


# --- the assistant's bom tool ----------------------------------------------------------------------------------------


def test_the_assistant_reads_the_totals_with_the_role_of_the_person(two_projects, db):
    import json

    from sqlalchemy import select

    from almlight.modules.assistant import tools
    from almlight.modules.identity.models import User
    from almlight.modules.projects.models import Project

    w = two_projects
    project = db.execute(select(Project).where(Project.key == "AAA")).scalar_one()

    def run(username):
        user = db.execute(select(User).where(User.username == username)).scalar_one()
        db.info.clear()
        return tools.BY_NAME["bom"].run(tools.Context(db, project, user), {"key": w["top"]})

    seen = run("ann")
    assert seen["totals"]["mass_g"] == {"value": 20, "incomplete_lines": 0, "hidden_lines": 2}
    assert "987" not in json.dumps(seen) and "Beta" not in json.dumps(seen)
    assert run("bob")["totals"]["mass_g"]["value"] == 2986.462


# --- an export read by someone who cannot see every line ---------------------------------------------------------------


def test_an_export_with_hidden_lines_imports_again_and_skips_them(two_projects):
    w = two_projects
    ann = w["a_only"]
    base = f"/projects/AAA/items/{w['top']}"
    for fmt, name in (("csv", "bom.csv"), ("xlsx", "bom.xlsx")):
        raw = ann.get(f"{base}/bom.{fmt}").content
        res = upload(ann, "AAA", raw, w["top"], name=name)
        assert not [r for r in res["results"] if r["action"] == "error"], res
        assert res["summary"] == {"unchanged": 1} and res["warnings"] == ["hidden_line_skipped"], res
        # nothing was written for the lines that were hidden
        applied = upload(ann, "AAA", raw, w["top"], name=name, dry=False)
        assert applied["applied"] is True and applied["lines"] == 1, applied
    assert len(bom(w["admin"], "AAA", w["top"])["rows"]) == 4  # as it was: the own part, two lines of BBB and one below them


def test_a_row_without_key_type_and_title_is_still_refused_unless_it_is_a_hidden_line(team, project):
    c = team["contributor"]
    top = element(c, project, "Top", level="product")
    res = upload(c, project, b"level,key,type,title,project\n1,,,,\n", top)
    assert [r["action"] for r in res["results"]] == ["error"] and "warnings" not in res
    res = upload(c, project, f"level,key,type,title,project\n1,,,,{project}\n".encode(), top)  # its own project
    assert [r["action"] for r in res["results"]] == ["error"]
    res = upload(c, project, b"level,key,type,title,project\n1,,,,ZZZ\n", top)  # another project: a hidden line
    assert res["results"] == [] and res["warnings"] == ["hidden_line_skipped"]


def test_the_file_name_of_an_export_carries_the_parsed_date_only(team, project):
    c = team["contributor"]
    top = element(c, project, "Top", level="product")
    url = f"/api/v1/projects/{project}/items/{top}/bom.csv"
    ok = c.c.get(f"{url}?effective=2026-12-01")
    assert ok.headers["content-disposition"] == f'attachment; filename="{top}-BOM-2026-12-01.csv"'
    # only the first ten characters are a date: what follows must not reach the header
    sneaky = c.c.get(f"{url}?effective=2026-12-01%22%3B%20x%3D%22y%0D%0AX-Injected%3A%201")
    assert sneaky.status_code == 200 and "x-injected" not in sneaky.headers
    assert sneaky.headers["content-disposition"] == f'attachment; filename="{top}-BOM-2026-12-01.csv"'
    assert c.c.get(f"{url}?effective=not-a-date").status_code == 422
