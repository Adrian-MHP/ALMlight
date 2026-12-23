"""Structure views: several structures over the same items (engineering, manufacturing), each its own structural link
type; the structure compare / accountability check; a structure derived by reference; and what every other place that
reads "the structure" does (docs/12, ADR-0047)."""

from __future__ import annotations

import csv
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from almlight.modules.audit.models import AuditEntry
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from tests.conftest import new_item

# --- a product with an engineering and a manufacturing structure --------------------------------------------------


def part(api, project, title, pn=None, level="component", type_="system_element"):
    fields = {"level": level}
    if pn:
        fields["part_number"] = pn
    return new_item(api, project, type_, title, fields=fields)["key"]


def line(api, project, src, dst, qty=None, type_="contains", **attrs):
    attributes = {**({"quantity": qty} if qty is not None else {}), **attrs}
    return api.post(f"/projects/{project}/links", {"type": type_, "source": src, "target": dst,
                                                   "attributes": attributes}, expect=201)


def mfg_root(api, project, title="Manufacturing"):
    return new_item(api, project, "manufacturing_assembly", title, fields={"level": "product"})["key"]


def world(c, project):
    """Engineering: E -(2)-> A, E -(2)-> P1, E -(1)-> P2, E -(1)-> P6, A -(4)-> P3, A -(1)-> P1.
    Leaf totals: P1 = 2 + 2 x 1 = 4, P2 = 1, P3 = 2 x 4 = 8, P6 = 1.
    Manufacturing M: P1 x 4, P2 x 2 (differs), P3 x 8, Glue x 1 (only there); P6 is missing."""
    w = {"e": part(c, project, "Engineering root", level="product"), "a": part(c, project, "Assembly A", level="module"),
         "p1": part(c, project, "Part 1", "PN-1"), "p2": part(c, project, "Part 2", "PN-2"),
         "p3": part(c, project, "Part 3", "PN-3"), "p6": part(c, project, "Part 6", "PN-6"),
         "glue": part(c, project, "Glue", "G-1"), "m": mfg_root(c, project)}
    line(c, project, w["e"], w["a"], 2)
    line(c, project, w["e"], w["p1"], 2)
    line(c, project, w["e"], w["p2"], 1)
    line(c, project, w["e"], w["p6"], 1)
    line(c, project, w["a"], w["p3"], 4)
    line(c, project, w["a"], w["p1"], 1)
    for key, qty in (("p1", 4), ("p2", 2), ("p3", 8), ("glue", 1)):
        line(c, project, w["m"], w[key], qty, type_="assembled_from")
    return w


def compare(api, project, w, left="e", right="m", expect=200, **query):
    q = {"left": w[left], "right": w[right], "left_view": "engineering", "right_view": "manufacturing", **query}
    return api.get(f"/projects/{project}/structure-compare", params=q, expect=expect)


def rows_of(res):
    return {r["match"]: r for r in res["rows"]}


def counts(db):
    db.rollback()  # a fresh read of what the API committed
    return tuple(db.execute(select(func.count()).select_from(m)).scalar_one() for m in (Item, Link, AuditEntry))


def set_config(manager, project, edit):
    cfg = manager.get(f"/projects/{project}/config")["config"]
    edit(cfg)
    return manager.put(f"/projects/{project}/config", {"config": cfg}, expect=(200, 422))


# --- the views of the model ---------------------------------------------------------------------------------------


def test_the_shipped_model_has_an_engineering_and_a_manufacturing_view(team, project):
    c = team["contributor"]
    w = world(c, project)
    eng = c.get(f"/projects/{project}/items/{w['e']}/bom")  # no view: the first one, engineering
    assert eng["view"] == "engineering" and [v["key"] for v in eng["views"]] == ["engineering", "manufacturing"]
    assert {r["title"] for r in eng["rows"]} == {"Assembly A", "Part 1", "Part 2", "Part 3", "Part 6"}
    assert all(r["link_type"] == "contains" for r in eng["rows"])
    mfg = c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")
    assert {r["title"] for r in mfg["rows"]} == {"Part 1", "Part 2", "Part 3", "Glue"}
    assert all(r["link_type"] == "assembled_from" for r in mfg["rows"])


def test_a_view_follows_only_its_own_lines_and_a_consumed_item_shows_no_engineering_children(team, project):
    c = team["contributor"]
    w = world(c, project)
    line(c, project, w["m"], w["a"], 1, type_="assembled_from")  # bought as an assembly: A is a leaf here
    rows = c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")["rows"]
    mine = next(r for r in rows if r["key"] == w["a"])
    assert mine["has_children"] is False and mine["level"] == 1
    assert w["p3"] not in {r["key"] for r in rows if r["level"] > 1}  # the engineering children of A are not here
    # the engineering view of the same root sees nothing of the manufacturing lines
    assert c.get(f"/projects/{project}/items/{w['m']}/bom")["rows"] == []


def test_an_unknown_view_is_refused_everywhere(team, project):
    c = team["contributor"]
    w = world(c, project)
    base = f"/projects/{project}/items/{w['e']}"
    for url in (f"{base}/bom?view=nope", f"{base}/bom.csv?view=nope", f"{base}/where-used?view=nope",
                f"{base}/tree?view=nope"):
        assert c.get(url, expect=422)["error"]["message"] == "'nope' is not a structure view of this project", url
    assert compare(c, project, w, left_view="nope", expect=422)
    assert c.post(f"{base}/move", {"parent": w["a"], "view": "nope"}, expect=422)


def test_bom_views_are_validated_on_model_save(team, project):
    m = team["manager"]

    def views(*vs):
        return lambda cfg: cfg["semantics"].update(bom_views=list(vs))

    ok = {"key": "engineering", "label": "Engineering", "links": ["contains"]}
    refused = {
        "a link type that is not structural": views({"key": "x", "label": "X", "links": ["satisfies"]}),
        "an unknown link type": views({"key": "x", "label": "X", "links": ["no_such_link"]}),
        "a view key twice": views(ok, {**ok, "links": ["assembled_from"]}),
        "a link type in two views": views(ok, {"key": "mfg", "label": "M", "links": ["contains"]}),
        "a view without a link type": views({"key": "x", "label": "X", "links": []}),
        "a view key that is no key": views({"key": "Not A Key", "label": "X", "links": ["contains"]}),
    }
    for what, edit in refused.items():
        res = set_config(m, project, edit)
        assert res["error"]["message"] == "Invalid configuration", what
    assert "error" not in set_config(m, project, views(ok, {"key": "mfg", "label": "M", "links": ["assembled_from"]}))


def test_without_bom_views_everything_behaves_as_it_always_did(team, project):
    c, m = team["contributor"], team["manager"]
    w = world(c, project)
    set_config(m, project, lambda cfg: cfg["semantics"].update(bom_views=[]))
    # one implicit view over every structural link type: both structures are walked together
    res = c.get(f"/projects/{project}/items/{w['e']}/bom")
    assert res["view"] == "structure" and [v["key"] for v in res["views"]] == ["structure"]
    assert {r["title"] for r in res["rows"]} == {"Assembly A", "Part 1", "Part 2", "Part 3", "Part 6"}
    line(c, project, w["e"], w["glue"], 1, type_="assembled_from")  # a line of the second link type counts as well
    res = c.get(f"/projects/{project}/items/{w['e']}/bom")
    assert "Glue" in {r["title"] for r in res["rows"]}
    assert c.get(f"/projects/{project}/items/{w['e']}/bom?view=structure")["rows"] == res["rows"]
    c.get(f"/projects/{project}/items/{w['e']}/bom?view=engineering", expect=422)
    # a move works on every structural line, as before
    c.post(f"/projects/{project}/items/{w['p6']}/move", {"parent": w["a"]})
    assert w["a"] in {r["key"] for r in c.get(f"/projects/{project}/items/{w['p6']}/where-used")["paths"][0]}


# --- where-used, move, create, import, export: per view -----------------------------------------------------------


def test_where_used_per_view(team, project):
    c = team["contributor"]
    w = world(c, project)
    url = f"/projects/{project}/items/{w['p1']}/where-used"
    assert set(c.get(url)["direct_parents"]) == {w["e"], w["a"], w["m"]}  # no view: every structure
    assert set(c.get(f"{url}?view=engineering")["direct_parents"]) == {w["e"], w["a"]}
    assert c.get(f"{url}?view=manufacturing")["direct_parents"] == [w["m"]]


def test_moving_a_line_in_one_view_leaves_the_other_view_untouched(team, project):
    c = team["contributor"]
    w = world(c, project)
    station = new_item(c, project, "manufacturing_assembly", "Station 1", fields={"level": "station"})["key"]
    line(c, project, w["m"], station, 1, type_="assembled_from")
    mfg_before = {r["key"]: r for r in c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")["rows"]}
    eng_before = c.get(f"/projects/{project}/items/{w['e']}/bom")["rows"]
    c.post(f"/projects/{project}/items/{w['p1']}/move", {"parent": station, "view": "manufacturing"})
    mfg = c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")["rows"]
    moved = next(r for r in mfg if r["key"] == w["p1"])
    assert moved["level"] == 2 and moved["quantity"] == 4 and moved["link_type"] == "assembled_from"  # it keeps its line
    assert mfg_before[w["p1"]]["level"] == 1
    assert c.get(f"/projects/{project}/items/{w['e']}/bom")["rows"] == eng_before  # the engineering lines: untouched
    # without a view the default view is moved: the manufacturing line stays where it is
    c.post(f"/projects/{project}/items/{w['p2']}/move", {"parent": w["a"]})
    assert {r["level"] for r in c.get(f"/projects/{project}/items/{w['e']}/bom")["rows"] if r["key"] == w["p2"]} == {2}
    assert next(r for r in c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")["rows"]
                if r["key"] == w["p2"])["level"] == 1  # still directly below the manufacturing root


def test_move_needs_a_contributor(team, project):
    c, v = team["contributor"], team["viewer"]
    w = world(c, project)
    v.post(f"/projects/{project}/items/{w['p1']}/move", {"parent": w["a"], "view": "engineering"}, expect=403)


def test_a_new_item_below_a_parent_gets_the_link_type_of_the_chosen_view(team, project):
    c = team["contributor"]
    w = world(c, project)
    made = c.post(f"/projects/{project}/items", {"type": "system_element", "title": "Fixture", "parent": w["m"],
                                                 "view": "manufacturing", "fields": {"level": "component"}}, expect=201)
    rows = c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")["rows"]
    assert next(r for r in rows if r["key"] == made["key"])["link_type"] == "assembled_from"
    plain = c.post(f"/projects/{project}/items", {"type": "system_element", "title": "Bracket", "parent": w["e"],
                                                  "fields": {"level": "component"}}, expect=201)  # no view: default
    rows = c.get(f"/projects/{project}/items/{w['e']}/bom")["rows"]
    assert next(r for r in rows if r["key"] == plain["key"])["link_type"] == "contains"
    c.post(f"/projects/{project}/items", {"type": "system_element", "title": "X", "parent": w["m"], "view": "nope",
                                          "fields": {"level": "component"}}, expect=422)


def upload(api, project, content, **form):
    return api.post(f"/projects/{project}/import", files={"file": ("p.csv", io.BytesIO(content.encode()), "text/csv")},
                    data={"dry_run": "false", **form}, expect=(200, 422))


def test_structure_import_per_view(team, project):
    c = team["contributor"]
    w = world(c, project)
    file = "level,key,type,title,line.quantity\n1,#a,system_element,Clip,6\n"
    res = upload(c, project, file, parent=w["m"], view="manufacturing")
    assert res["applied"] is True, res
    rows = c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")["rows"]
    assert next(r for r in rows if r["title"] == "Clip")["link_type"] == "assembled_from"
    # a structure_link outside the view is refused; one inside is fine
    bad = upload(c, project, file.replace("Clip", "Clip 2"), parent=w["m"], view="manufacturing",
                 structure_link="contains")
    assert bad["error"]["message"] == "'contains' is not a link type of the view 'manufacturing'"
    assert upload(c, project, file.replace("Clip", "Clip 3"), parent=w["m"], view="manufacturing",
                  structure_link="assembled_from")["applied"] is True
    assert upload(c, project, file, parent=w["m"], view="nope")["error"]["message"] == \
        "'nope' is not a structure view of this project"


def test_a_view_with_several_link_types_needs_the_link_to_be_named(team, project):
    m, c = team["manager"], team["contributor"]
    w = world(c, project)

    def two_types(cfg):
        cfg["link_types"].append({"key": "assembled_extra", "label": "also assembled from", "reverse_label": "x",
                                  "structural": True, "sources": ["manufacturing_assembly"],
                                  "targets": ["system_element"],
                                  "attributes": [{"key": "quantity", "label": "Quantity", "type": "number"}]})
        cfg["semantics"]["bom_views"][1]["links"].append("assembled_extra")

    assert "error" not in set_config(m, project, two_types)
    res = upload(c, project, "level,key,type,title,line.quantity\n1,#a,system_element,Clip,6\n", parent=w["m"],
                 view="manufacturing")
    assert "name one as structure_link" in res["error"]["message"]


def test_the_export_of_a_second_view_has_a_file_name_of_its_own(team, project):
    c = team["contributor"]
    w = world(c, project)
    eng = c.get(f"/projects/{project}/items/{w['e']}/bom.csv")
    assert eng.headers["content-disposition"] == f'attachment; filename="{w["e"]}-BOM.csv"'
    mfg = c.get(f"/projects/{project}/items/{w['m']}/bom.csv?view=manufacturing")
    assert mfg.headers["content-disposition"] == f'attachment; filename="{w["m"]}-BOM-manufacturing.csv"'
    assert "Glue" in mfg.content.decode("utf-8-sig")


# --- the decisions for the other readers of "the structure" -------------------------------------------------------


def test_the_tree_follows_one_view_when_asked_and_all_of_them_otherwise(team, project):
    c = team["contributor"]
    w = world(c, project)
    line(c, project, w["e"], w["glue"], 1, type_="assembled_from")  # a manufacturing line owned by an engineering item
    url = f"/projects/{project}/items/{w['e']}/tree"
    assert w["glue"] in {k["key"] for k in c.get(url)["children"]}
    assert w["glue"] not in {k["key"] for k in c.get(f"{url}?view=engineering")["children"]}


def test_the_parent_column_of_the_item_list_is_the_default_view(team, project):
    c = team["contributor"]
    w = world(c, project)
    raw = c.get(f"/projects/{project}/export.csv").content.decode("utf-8-sig")
    parent = {r["key"]: r["parent"] for r in csv.DictReader(io.StringIO(raw))}
    assert parent[w["p1"]] in (w["e"], w["a"]) and parent[w["glue"]] == ""  # the manufacturing parent is not in it


def test_the_release_guard_covers_every_structure(team, project, db):
    """contained_items_released looks below an item along every view: a manufacturing line counts as well."""
    from almlight.modules.identity.models import User
    from almlight.modules.projects.models import Project
    from almlight.modules.workflow import engine

    c = team["contributor"]
    w = world(c, project)
    db.rollback()
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    admin = db.execute(select(User).where(User.username == "admin")).scalar_one()
    root = db.execute(select(Item).where(Item.project_id == proj.id, Item.key == w["m"])).scalar_one()
    problems = engine._guard_failures(db, proj, root, "contained_items_released", viewer=admin)
    assert any(w["glue"] in p for p in problems)  # the items below M are only reachable by assembled_from lines


def test_the_reuse_kpi_counts_the_default_view_only(team, project, db):
    from almlight.modules.projects.models import Project
    from almlight.modules.reports import kpis

    c = team["contributor"]
    w = world(c, project)
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    before = kpis.reuse(db, proj)
    line(c, project, w["m"], w["p6"], 1, type_="assembled_from")  # one more structure using Part 6
    db.rollback()
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    assert proj.model.default_scope_links() == ["contains"]
    assert kpis.reuse(db, proj) == before  # the manufacturing structure is not a reuse of the design


# --- the structure compare ----------------------------------------------------------------------------------------


def test_identity_compare_matches_a_hand_calculation(team, project):
    c = team["contributor"]
    w = world(c, project)
    res = compare(c, project, w)
    assert res["summary"] == {"only_left": 1, "only_right": 1, "quantity_differs": 1, "multiple": 0, "matched": 2,
                              "hidden": 0, "excluded": 0}
    rows = rows_of(res)
    assert rows[w["p1"]]["category"] == "matched" and rows[w["p1"]]["left_quantity"] == 4  # 2 + 2 x 1, rolled down
    assert rows[w["p3"]]["category"] == "matched" and rows[w["p3"]]["right_quantity"] == 8  # 2 x 4
    assert rows[w["p2"]]["category"] == "quantity_differs" and rows[w["p2"]]["difference"] == 1
    assert rows[w["p6"]]["category"] == "only_left" and rows[w["glue"]]["category"] == "only_right"
    assert res["left"]["view"] == "engineering" and res["right"]["view"] == "manufacturing" and not res["partial"]
    # the same root in two views: nothing in common
    both = compare(c, project, w, right="e", right_view="engineering")
    assert both["summary"]["matched"] == 4 and both["summary"]["only_left"] == both["summary"]["only_right"] == 0


def test_compare_of_all_lines_includes_the_assemblies(team, project):
    c = team["contributor"]
    w = world(c, project)
    res = compare(c, project, w, scope="all")
    assert rows_of(res)[w["a"]]["category"] == "only_left" and res["summary"]["only_left"] == 2


def test_exclude_drops_the_lines_that_never_need_a_counterpart(team, project):
    c = team["contributor"]
    w = world(c, project)
    res = compare(c, project, w, exclude="part_number:G-1")
    assert res["summary"]["only_right"] == 0 and res["summary"]["excluded"] == 1 and w["glue"] not in rows_of(res)
    compare(c, project, w, exclude="colour:red", expect=422)  # an unknown field in the query
    compare(c, project, w, exclude="just words", expect=422)  # a query of conditions, not free text


def test_field_match_compares_equal_field_values_and_flags_what_is_ambiguous(team, project):
    c = team["contributor"]
    w = world(c, project)
    m2 = mfg_root(c, project, "Second manufacturing structure")
    x1 = part(c, project, "Part 1 as built", " pn-1 ")  # the same part number, written differently
    x2 = part(c, project, "Part 2 as built", "PN-2")
    x3a, x3b = part(c, project, "Part 3 lot A", "PN-3"), part(c, project, "Part 3 lot B", "PN-3")
    x9 = part(c, project, "Unnumbered part")
    for key, qty in ((x1, 3), (x2, 1), (x3a, 4), (x3b, 4), (x9, 1)):
        line(c, project, m2, key, qty, type_="assembled_from")
    w["m2"] = m2
    res = compare(c, project, w, right="m2", match="field:part_number")
    assert res["summary"] == {"only_left": 1, "only_right": 1, "quantity_differs": 1, "multiple": 1, "matched": 1,
                              "hidden": 0, "excluded": 0}
    rows = rows_of(res)
    assert rows["PN-1"]["category"] == "quantity_differs" and rows["PN-1"]["left_quantity"] == 4
    assert rows["PN-1"]["right_quantity"] == 3
    assert rows["PN-2"]["category"] == "matched"
    assert rows["PN-3"]["category"] == "multiple" and rows["PN-3"]["right_quantity"] == 8  # two items, summed
    assert len(rows["PN-3"]["right"]) == 2
    assert rows[x9]["category"] == "only_right" and rows[x9]["note"] == "no value in part_number"
    compare(c, project, w, right="m2", match="field:no_such_field", expect=422)


def test_link_match_follows_the_link_from_the_right_item_to_the_left_one(team, project):
    c = team["contributor"]
    w = world(c, project)
    m3 = mfg_root(c, project, "Derived manufacturing structure")
    y1, y2, y3, y4 = (part(c, project, f"Made {n}") for n in ("1", "2", "3", "4"))
    for key, qty in ((y1, 4), (y2, 1), (y3, 8), (y4, 1)):
        line(c, project, m3, key, qty, type_="assembled_from")
    c.post(f"/projects/{project}/links", {"type": "relates_to", "source": y1, "target": w["p1"]}, expect=201)
    c.post(f"/projects/{project}/links", {"type": "relates_to", "source": y2, "target": w["p2"]}, expect=201)
    c.post(f"/projects/{project}/links", {"type": "relates_to", "source": y4, "target": w["p3"]}, expect=201)
    c.post(f"/projects/{project}/links", {"type": "relates_to", "source": y4, "target": w["p6"]}, expect=201)
    w["m3"] = m3
    res = compare(c, project, w, right="m3", match="link:relates_to")
    rows = rows_of(res)
    assert rows[w["p1"]]["category"] == "matched" and rows[w["p2"]]["category"] == "matched"
    assert rows[w["p3"]]["category"] == "multiple" and rows[w["p6"]]["category"] == "multiple"  # y4 matches two
    assert rows[y3]["category"] == "only_right" and rows[y3]["note"] == "not linked by relates_to"
    compare(c, project, w, right="m3", match="link:no_such_link", expect=422)
    compare(c, project, w, match="similar", expect=422)


def test_the_compare_can_be_exported_and_escapes_formulas(team, project):
    c = team["contributor"]
    w = world(c, project)
    c.patch(f"/projects/{project}/items/{w['glue']}", {"title": "=HYPERLINK(\"http://x\")"})
    q = {"left": w["e"], "right": w["m"], "left_view": "engineering", "right_view": "manufacturing"}
    csv_res = c.get(f"/projects/{project}/structure-compare.csv", params=q)
    rows = list(csv.reader(io.StringIO(csv_res.content.decode("utf-8-sig"))))
    assert rows[0][:3] == ["category", "match", "left"] and len(rows) == 6
    assert all(not cell.startswith("=") for r in rows for cell in r)
    xlsx = c.get(f"/projects/{project}/structure-compare.xlsx", params=q)
    wb = load_workbook(io.BytesIO(xlsx.content))
    assert wb.sheetnames == ["Compare", "Summary"]
    assert all(not str(cell.value or "").startswith("=") for row in wb["Compare"].iter_rows() for cell in row)
    c.get(f"/projects/{project}/structure-compare.pdf", params=q, expect=422)


def test_a_structure_too_large_to_compare_is_refused(team, project, monkeypatch):
    from almlight.modules.bom import compare as mod

    c = team["contributor"]
    w = world(c, project)
    monkeypatch.setattr(mod, "MAX_LINES", 3)
    assert "too large to compare" in compare(c, project, w, expect=422)["error"]["message"]


# --- hidden lines of other projects -------------------------------------------------------------------------------


@pytest.fixture
def two_projects(admin, make_user):
    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    w = {"admin": admin}
    w["a_only"], _ = make_user("contributor", "AAA", "ann")
    w["both"], bob = make_user("contributor", "AAA", "bob")
    admin.put("/projects/BBB/members", {"user_id": bob["id"], "role": "viewer"})
    w["left"] = part(admin, "AAA", "Alpha product", level="product")
    w["own"] = part(admin, "AAA", "Alpha part", "PN-1")
    w["right"] = mfg_root(admin, "AAA", "Alpha manufacturing")
    part(admin, "BBB", "Filler 1"), part(admin, "BBB", "Filler 2")  # so that the secret part's key is its own
    w["secret"] = part(admin, "BBB", "Beta secret part", "PN-1")
    line(admin, "AAA", w["left"], w["own"], 1)
    line(admin, "AAA", w["right"], f"BBB:{w['secret']}", 1, type_="assembled_from")
    return w


def test_a_hidden_line_is_counted_and_never_matched_by_field(two_projects):
    w = two_projects
    q = {"left": w["left"], "right": w["right"], "left_view": "engineering", "right_view": "manufacturing"}
    seen = w["a_only"].get("/projects/AAA/structure-compare", params={**q, "match": "field:part_number"})
    # the secret part has the same part number as the visible one: if it were matched, that would be a leak
    assert seen["summary"] == {"only_left": 1, "only_right": 0, "quantity_differs": 0, "multiple": 0, "matched": 0,
                               "hidden": 1, "excluded": 0}
    assert seen["partial"] is True and "secret" not in str(seen).lower() \
        and w["secret"] not in str(seen)
    also = w["a_only"].get("/projects/AAA/structure-compare", params=q)  # identity
    assert also["summary"]["hidden"] == 1 and also["summary"]["matched"] == 0
    full = w["both"].get("/projects/AAA/structure-compare", params={**q, "match": "field:part_number"})
    assert full["summary"]["matched"] == 1 and full["summary"]["hidden"] == 0 and not full["partial"]


def test_a_root_in_a_project_the_reader_cannot_read_is_not_found(two_projects):
    w = two_projects
    other = part(w["admin"], "BBB", "Beta root", level="product")
    url = "/projects/AAA/structure-compare"
    unreadable = w["a_only"].get(url, params={"left": f"BBB:{other}", "right": w["right"]}, expect=404)
    unknown = w["a_only"].get(url, params={"left": f"ZZZ:{other}", "right": w["right"]}, expect=404)
    right_side = w["a_only"].get(url, params={"left": w["left"], "right": f"BBB:{other}"}, expect=404)
    assert unreadable["error"]["message"] == "Project 'BBB' not found"  # the same as for a project that is not there
    assert unknown["error"]["message"] == "Project 'ZZZ' not found" and right_side["error"]["message"] == \
        unreadable["error"]["message"]
    ok = w["both"].get(url, params={"left": f"BBB:{other}", "right": w["right"], "right_view": "manufacturing"})
    assert ok["left"]["project"] == "BBB"


# --- derive a structure by reference ------------------------------------------------------------------------------


def derive(api, project, key, mode="flat", expect=200, **extra):
    body = {"target_view": "manufacturing", "mode": mode,
            "root": {"type": "manufacturing_assembly", "title": f"Derived ({mode})", "fields": {"level": "product"}},
            **extra}
    return api.post(f"/projects/{project}/items/{key}/derive-structure", body, expect=expect)


def test_derive_flat_puts_every_leaf_below_the_new_root_over_the_same_items(team, project, db):
    c = team["contributor"]
    w = world(c, project)
    before = counts(db)
    res = derive(c, project, w["e"], dry_run=False)
    assert res["dry_run"] is False and res["root"]["key"] and res["counts"]["lines"] == 4
    after = counts(db)
    assert after[0] == before[0] + 1 and after[1] == before[1] + 4  # one new item (the root), four lines: no copies
    rows = c.get(f"/projects/{project}/items/{res['root']['key']}/bom?view=manufacturing")["rows"]
    assert {(r["key"], r["total_quantity"]) for r in rows} == {(w["p1"], 4), (w["p2"], 1), (w["p3"], 8), (w["p6"], 1)}
    assert all(r["level"] == 1 and r["link_type"] == "assembled_from" for r in rows)
    # the engineering structure is as it was, and the derived one accounts for all of it
    again = c.get(f"/projects/{project}/items/{w['e']}/bom")["rows"]
    assert len(again) == 6  # A, P3 and P1 below it, and P1, P2 and P6 directly
    w["d"] = res["root"]["key"]
    assert compare(c, project, w, right="d")["summary"] == {"only_left": 0, "only_right": 0, "quantity_differs": 0,
                                                            "multiple": 0, "matched": 4, "hidden": 0, "excluded": 0}
    audit = db.execute(select(AuditEntry).where(AuditEntry.action == "structure.derived")).scalars().all()
    assert len(audit) == 1


def test_derive_copy_keeps_the_hierarchy_over_the_same_items(team, project, db):
    c = team["contributor"]
    w = world(c, project)
    before = counts(db)
    res = derive(c, project, w["e"], mode="copy", dry_run=False)
    after = counts(db)
    assert after[0] == before[0] + 1 and after[1] == before[1] + 6 and res["counts"]["lines"] == 6
    rows = c.get(f"/projects/{project}/items/{res['root']['key']}/bom?view=manufacturing")["rows"]
    by = {(r["level"], r["key"]): r for r in rows}
    assert by[(1, w["a"])]["quantity"] == 2 and by[(2, w["p3"])]["quantity"] == 4 and by[(2, w["p1"])]["quantity"] == 1
    assert by[(2, w["p3"])]["total_quantity"] == 8  # rolled down as in the engineering structure
    # the lines below A are lines of A in the manufacturing link type: the engineering lines are not touched
    assert {r["link_type"] for r in c.get(f"/projects/{project}/items/{w['e']}/bom")["rows"]} == {"contains"}
    # deriving again below the same items finds the lines of A already there
    twice = derive(c, project, w["e"], mode="copy", dry_run=False)
    assert twice["counts"]["existing"] == 2 and twice["counts"]["lines"] == 4


def test_a_dry_run_writes_and_audits_nothing(team, project, db):
    c = team["contributor"]
    w = world(c, project)
    before = counts(db)
    for mode in ("flat", "copy"):
        res = derive(c, project, w["e"], mode=mode)  # the dry run is the default
        assert res["dry_run"] is True and res["root"]["key"] is None and res["problems"] == []
        assert res["counts"]["lines"] == (4 if mode == "flat" else 6) and res["preview"]
        explicit = derive(c, project, w["e"], mode=mode, dry_run=True)
        assert explicit["counts"] == res["counts"]
    assert counts(db) == before


def test_derive_refuses_what_it_cannot_do(team, project, db):
    c, v = team["contributor"], team["viewer"]
    w = world(c, project)
    assert v.post(f"/projects/{project}/items/{w['e']}/derive-structure",
                  {"target_view": "manufacturing", "mode": "flat", "root": {"type": "manufacturing_assembly",
                                                                            "title": "X"}}, expect=403)
    derive(c, project, w["e"], target_view="nope", expect=422)
    derive(c, project, w["e"], source_view="nope", expect=422)
    body = {"target_view": "manufacturing", "mode": "sideways", "root": {"type": "manufacturing_assembly", "title": "X"}}
    c.post(f"/projects/{project}/items/{w['e']}/derive-structure", body, expect=422)
    c.post(f"/projects/{project}/items/{w['e']}/derive-structure",
           {**body, "mode": "flat", "root": {"type": "no_such_type", "title": "X"}}, expect=422)
    c.post(f"/projects/{project}/items/{w['e']}/derive-structure",
           {**body, "mode": "flat", "root": {"type": "manufacturing_assembly", "title": "  "}}, expect=422)
    c.post(f"/projects/{project}/items/{w['e']}/derive-structure",
           {**body, "mode": "flat", "root": {"type": "manufacturing_assembly", "title": "X", "fields": {"level": "x"}}},
           expect=422)
    before = counts(db)
    assert derive(c, project, w["m"], dry_run=False, source_view="engineering", expect=422)  # nothing below M there
    assert counts(db) == before


def test_derive_is_capped(team, project, monkeypatch):
    from almlight.modules.bom import derive as mod

    c = team["contributor"]
    w = world(c, project)
    monkeypatch.setattr(mod, "MAX_LINES", 3)
    assert "more than 3 lines" in derive(c, project, w["e"], expect=422)["error"]["message"]


def test_derive_respects_frozen_items_when_the_link_type_does_not_allow_lines_on_them(team, project, db):
    c, m = team["contributor"], team["manager"]
    w = world(c, project)
    c.post(f"/projects/{project}/items/{w['a']}/transitions/freeze", {})
    dry = derive(c, project, w["e"], mode="copy")
    assert dry["problems"] == [] and dry["counts"]["lines"] == 6  # a manufacturing line may sit on a released element
    set_config(m, project, lambda cfg: next(lt for lt in cfg["link_types"] if lt["key"] == "assembled_from")
               .update(editable_on_frozen_source=False))
    dry = derive(c, project, w["e"], mode="copy")
    assert any(f"{w['a']} is frozen" in p for p in dry["problems"])
    before = counts(db)
    res = derive(c, project, w["e"], mode="copy", dry_run=False, expect=422)
    assert "frozen" in res["error"]["message"] and counts(db) == before  # refused as a whole: no root, no lines
    assert derive(c, project, w["e"], mode="flat")["problems"] == []  # a flat structure has no line on A


def test_derive_flat_refuses_what_it_cannot_add_up(team, project):
    c = team["contributor"]
    w = world(c, project)
    line(c, project, w["a"], w["p2"], 1, unit="m")  # Part 2 once without a unit (below E) and once in metres (below A)
    res = derive(c, project, w["e"])
    assert any("different units" in p for p in res["problems"])
    derive(c, project, w["e"], dry_run=False, expect=422)


# --- the demo ------------------------------------------------------------------------------------------------------


def test_the_demo_shows_a_finding_of_the_accountability_check(db, admin):
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    roots = admin.get("/projects/DEMO/items", params={"type": "manufacturing_assembly", "limit": 50})["items"]
    top = next(i for i in roots if i["fields"].get("level") == "product")
    product = next(i for i in admin.get("/projects/DEMO/items", params={"type": "system_element", "limit": 200})["items"]
                   if i["title"] == "Smart pressure transmitter")
    res = admin.get("/projects/DEMO/structure-compare", params={
        "left": product["key"], "right": top["key"], "left_view": "engineering", "right_view": "manufacturing"})
    assert res["summary"]["quantity_differs"] == 1 and res["summary"]["only_left"] == 0
    assert res["summary"]["only_right"] == 0 and res["summary"]["matched"] >= 8
    finding = next(r for r in res["rows"] if r["category"] == "quantity_differs")
    assert finding["left"][0]["title"] == "O-ring 12x2 FKM" and (finding["left_quantity"], finding["right_quantity"]) == (2, 3)
    assert admin.get("/admin/audit/verify")["ok"] is True


# --- derive and compare through a link ----------------------------------------------------------------------------


def with_instance_link(manager, project):
    """A non-structural link type from a physical item to the design item it is an instance of."""
    def add(cfg):
        cfg["link_types"].append({"key": "instance_of", "label": "instance of", "reverse_label": "instances",
                                  "sources": ["system_element"], "targets": ["system_element"]})
    assert "error" not in set_config(manager, project, add)


def instance(api, project, unit, design):
    return api.post(f"/projects/{project}/links", {"type": "instance_of", "source": unit, "target": design},
                    expect=201)


def mapped(**extra):
    return {"map_through": {"link": "instance_of"}, **extra}


@pytest.fixture
def unit(team, project):
    """A physical unit U -> S (assembly) -> c1 x2 pcs, c2 x3 pcs, c3 x4 m. Design items: d1 (c1 and c3), d2 (c2) and
    DS (S). The lines of c1 and c3 merge below DS - in different units, until fix_unit() makes them equal."""
    c, m = team["contributor"], team["manager"]
    with_instance_link(m, project)
    w = {"u": part(c, project, "Serial unit", level="product"), "s": part(c, project, "Unit sub-assembly", level="module"),
         "c1": part(c, project, "Found part 1"), "c2": part(c, project, "Found part 2"),
         "c3": part(c, project, "Found part 3"),
         "d1": part(c, project, "Design part 1", "PN-1"), "d2": part(c, project, "Design part 2", "PN-2"),
         "ds": part(c, project, "Design sub-assembly", level="module")}
    line(c, project, w["u"], w["s"], 1, unit="pcs")
    line(c, project, w["s"], w["c1"], 2, unit="pcs")
    line(c, project, w["s"], w["c2"], 3, unit="pcs")
    line(c, project, w["s"], w["c3"], 4, unit="m")
    w["links"] = {}
    for src, dst in (("c1", "d1"), ("c3", "d1"), ("c2", "d2"), ("s", "ds")):
        w["links"][src] = instance(c, project, w[src], w[dst])["id"]
    return w


def fix_unit(api, project, w):
    """c3 is counted in pcs as well: the lines that merge below d1 can now be added up."""
    rows = api.get(f"/projects/{project}/items/{w['s']}/bom")["rows"]
    link = next(r["link_id"] for r in rows if r["key"] == w["c3"])
    api.patch(f"/projects/{project}/links/{link}", {"attributes": {"quantity": 4, "unit": "pcs"}})


def set_quantity(api, project, w, parent, child, quantity):
    rows = api.get(f"/projects/{project}/items/{w[parent]}/bom")["rows"]
    link = next(r["link_id"] for r in rows if r["key"] == w[child])
    api.patch(f"/projects/{project}/links/{link}", {"attributes": {"quantity": quantity, "unit": "pcs"}})


def lines_of(api, project, root):
    rows = api.get(f"/projects/{project}/items/{root}/bom?view=manufacturing")["rows"]
    return {(r["level"], r["key"]): r for r in rows}


def test_a_mapped_derive_replaces_the_items_by_their_targets_and_merges_what_lands_together(team, project, unit):
    c, w = team["contributor"], unit
    fix_unit(c, project, w)
    res = derive(c, project, w["u"], mode="copy", dry_run=False, **mapped())
    assert res["mapping"]["mapped"] == 4 and res["mapping"]["unmapped"] == 0
    assert res["mapping"]["merged_into"] == [{"target": w["d1"], "sources": [w["c1"], w["c3"]]}]
    got = lines_of(c, project, res["root"]["key"])
    assert set(got) == {(1, w["ds"]), (2, w["d1"]), (2, w["d2"])}  # S became DS, its parts became the design parts
    assert got[(2, w["d1"])]["quantity"] == 6 and got[(2, w["d2"])]["quantity"] == 3  # 2 + 4 added up
    assert got[(2, w["d1"])]["total_quantity"] == 6 and got[(1, w["ds"])]["quantity"] == 1
    # the lines of DS are owned by DS: the engineering structure of the design items is not touched
    assert c.get(f"/projects/{project}/items/{w['ds']}/bom")["rows"] == []


def test_the_items_of_an_unmapped_level_are_lifted_to_the_nearest_mapped_ancestor(team, project, unit):
    c, w = team["contributor"], unit
    fix_unit(c, project, w)
    c.delete(f"/projects/{project}/links/{w['links']['s']}")  # S has no design item any more
    dry = derive(c, project, w["u"], mode="copy", **mapped())
    assert dry["mapping"]["unmapped"] == 1 and dry["mapping"]["unmapped_items"] == [w["s"]]
    assert dry["counts"]["lines"] == 2 and {p["parent"] for p in dry["preview"]} == {None}  # both below the new root
    res = derive(c, project, w["u"], mode="copy", dry_run=False, **mapped())
    got = lines_of(c, project, res["root"]["key"])
    assert {k: r["quantity"] for k, r in got.items()} == {(1, w["d1"]): 6, (1, w["d2"]): 3}


def test_a_mapped_flat_derive_sums_the_total_quantities_per_target(team, project, unit, db):
    c, w = team["contributor"], unit
    fix_unit(c, project, w)
    set_quantity(c, project, w, "u", "s", 2)  # two sub-assemblies: everything below doubles
    before = counts(db)
    res = derive(c, project, w["u"], mode="flat", dry_run=False, **mapped())
    got = lines_of(c, project, res["root"]["key"])
    assert {k: r["total_quantity"] for k, r in got.items()} == {(1, w["d1"]): 12, (1, w["d2"]): 6}  # (2 + 4) x 2, 3 x 2
    assert counts(db)[0] == before[0] + 1  # only the root is new: the items of the design stay what they are
    assert res["mapping"]["merged"] == 1 and res["counts"]["lines"] == 2


def test_a_unit_mismatch_while_merging_is_a_problem_and_nothing_is_written(team, project, unit, db):
    c, w = team["contributor"], unit  # c1 is in pcs (default), c3 in m: both map to d1
    before = counts(db)
    for mode in ("copy", "flat"):
        dry = derive(c, project, w["u"], mode=mode, **mapped())
        assert any("different units" in p for p in dry["problems"]), mode
        refused = derive(c, project, w["u"], mode=mode, dry_run=False, **mapped(), expect=422)
        assert "different units" in refused["error"]["message"]
    assert counts(db) == before


def test_an_item_with_several_targets_is_a_problem_never_a_guess(team, project, unit, db):
    c, w = team["contributor"], unit
    fix_unit(c, project, w)
    instance(c, project, w["c2"], w["d1"])  # c2 is now an instance of d1 and of d2
    before = counts(db)
    dry = derive(c, project, w["u"], mode="flat", **mapped())
    assert dry["mapping"]["ambiguous"] == 1
    assert dry["mapping"]["ambiguous_items"] == [{"item": w["c2"], "targets": [w["d1"], w["d2"]], "outside": 0}]
    assert any(f"{w['c2']} maps to more than one item" in p for p in dry["problems"])
    derive(c, project, w["u"], mode="flat", dry_run=False, **mapped(), expect=422)
    assert counts(db) == before


def test_a_target_equal_to_the_target_above_adds_no_line_to_itself(team, project, unit):
    c, w = team["contributor"], unit
    fix_unit(c, project, w)
    c.delete(f"/projects/{project}/links/{w['links']['c2']}")
    instance(c, project, w["c2"], w["ds"])  # c2 below S is an instance of DS, like S itself
    dry = derive(c, project, w["u"], mode="copy", **mapped())
    assert dry["mapping"]["same_as_parent"] == 1 and dry["problems"] == []
    assert {(p["parent"], p["key"]) for p in dry["preview"]} == {(None, w["ds"]), (w["ds"], w["d1"])}


def test_a_target_in_another_project_is_skipped_and_counted_never_named(admin, make_user):
    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    with_instance_link(admin, "AAA")
    ann, _ = make_user("contributor", "AAA", "ann")
    top = part(admin, "AAA", "Unit", level="product")
    own = part(admin, "AAA", "Own item")
    away = part(admin, "AAA", "Item that points away")
    design = part(admin, "AAA", "Design item", "PN-1")
    for n in range(9):  # so that the key of the secret item is its own: SE-10
        part(admin, "BBB", f"Filler {n}")
    secret = new_item(admin, "BBB", "system_element", "Beta secret design", fields={"level": "component"})["key"]
    for key in (own, away):
        line(admin, "AAA", top, key, 1)
    instance(admin, "AAA", own, design)
    admin.post("/projects/AAA/links", {"type": "instance_of", "source": away, "target": f"BBB:{secret}"}, expect=201)
    dry = derive(ann, "AAA", top, mode="flat", **mapped())
    assert dry["mapping"]["redacted"] == 1 and dry["counts"]["lines"] == 1
    assert "Beta" not in str(dry) and secret not in str(dry) and "BBB" not in str(dry)


def test_map_through_needs_a_known_link_type_that_is_not_structural(team, project, unit):
    c, w = team["contributor"], unit
    for link in ("contains", "assembled_from", "no_such_link"):
        derive(c, project, w["u"], mode="flat", map_through={"link": link}, expect=422)
    derive(c, project, w["u"], mode="flat", map_through={"link": "instance_of", "direction": "sideways"}, expect=422)


def test_mapped_derive_follows_the_same_roles_as_any_derive(team, project, unit, make_user, db):
    c, v, w = team["contributor"], team["viewer"], unit
    outsider, _ = make_user()  # no role in the project: it does not exist for them
    body = {"target_view": "manufacturing", "mode": "flat", **mapped(),
            "root": {"type": "manufacturing_assembly", "title": "X"}}
    assert v.post(f"/projects/{project}/items/{w['u']}/derive-structure", body, expect=403)
    assert outsider.post(f"/projects/{project}/items/{w['u']}/derive-structure", body, expect=404)
    fix_unit(c, project, w)
    before = counts(db)
    res = derive(c, project, w["u"], mode="flat", **mapped())  # the dry run
    assert res["dry_run"] is True and counts(db) == before and res["mapping"]["mapped"] == 4


def test_the_direction_in_follows_the_link_backwards(team, project, unit):
    c, w = team["contributor"], unit
    catalogue = part(c, project, "Catalogue structure", level="product")
    line(c, project, catalogue, w["d1"], 1)
    line(c, project, catalogue, w["d2"], 1)
    # d2 is the target of one instance (c2), d1 of two (c1, c3): going "in" replaces d2 by c2 and cannot choose for d1
    res = derive(c, project, catalogue, mode="flat", source_view="engineering",
                 map_through={"link": "instance_of", "direction": "in"})
    assert res["mapping"]["mapped"] == 1 and [p["key"] for p in res["preview"]] == [w["c2"]]
    assert res["mapping"]["ambiguous_items"] == [{"item": w["d1"], "targets": [w["c1"], w["c3"]], "outside": 0}]


def test_shared_target_compare_matches_items_that_point_to_the_same_item(team, project, unit):
    c, w = team["contributor"], unit
    right = part(c, project, "Second unit", level="product")
    e1, e2, e3, e4, f = (part(c, project, f"Other part {n}") for n in "12345")
    for key, qty in ((e1, 2), (e2, 1), (e3, 7), (e4, 1), (f, 3)):
        line(c, project, right, key, qty)
    for src, dst in ((e1, w["d1"]), (e2, w["d1"]), (e3, w["ds"]), (f, w["d2"])):
        instance(c, project, src, dst)  # e4 points nowhere
    w["right"] = right
    res = compare(c, project, w, left="u", right="right", left_view="engineering", right_view="engineering",
                  match="shared:instance_of", scope="leaves")
    rows = rows_of(res)
    assert rows[w["d1"]]["category"] == "multiple"  # c1 and c3 against e1 and e2
    assert rows[w["d2"]]["category"] == "matched" and rows[w["d2"]]["left_quantity"] == 3
    assert rows[w["ds"]]["category"] == "only_right"  # nothing of the left structure points to DS (S is not a leaf)
    assert rows[e4]["category"] == "only_right" and rows[e4]["note"] == "not mapped by instance_of"
    assert len(rows[w["d1"]]["left"]) == 2 and len(rows[w["d1"]]["right"]) == 2
    compare(c, project, w, left="u", right="right", match="shared:no_such_link", expect=422)
    compare(c, project, w, left="u", right="right", match="shared:instance_of:sideways", expect=422)
    swapped = compare(c, project, w, left="right", right="u", left_view="engineering", right_view="engineering",
                      match="shared:instance_of")
    assert rows_of(swapped)[w["d2"]]["category"] == "matched"


def test_a_shared_target_the_reader_cannot_read_is_not_a_match(admin, make_user):
    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    with_instance_link(admin, "AAA")
    ann, _ = make_user("contributor", "AAA", "ann")
    left, right = part(admin, "AAA", "Left", level="product"), part(admin, "AAA", "Right", level="product")
    a, b = part(admin, "AAA", "Item a"), part(admin, "AAA", "Item b")
    line(admin, "AAA", left, a, 1)
    line(admin, "AAA", right, b, 1)
    for n in range(9):
        part(admin, "BBB", f"Filler {n}")
    secret = new_item(admin, "BBB", "system_element", "Beta secret target", fields={"level": "component"})["key"]
    for src in (a, b):
        admin.post("/projects/AAA/links", {"type": "instance_of", "source": src, "target": f"BBB:{secret}"},
                   expect=201)
    q = {"left": left, "right": right, "match": "shared:instance_of"}
    seen = ann.get("/projects/AAA/structure-compare", params=q)
    assert seen["summary"]["matched"] == 0 and seen["summary"]["only_left"] == 1 and seen["summary"]["only_right"] == 1
    assert secret not in str(seen) and "secret" not in str(seen).lower()
    full = admin.get("/projects/AAA/structure-compare", params=q)  # the admin reads BBB: a match, named PROJ:KEY
    assert full["summary"]["matched"] == 1 and full["rows"][0]["match"] == f"BBB:{secret}"


def test_the_far_end_of_a_shared_match_is_stamped_and_audited_in_its_project(admin, make_user):
    for key in ("AAA", "CCC"):
        admin.post("/projects", {"key": key, "name": key.title(), "template": "systems_engineering"})
    with_instance_link(admin, "AAA")
    left, right = part(admin, "AAA", "Left", level="product"), part(admin, "AAA", "Right", level="product")
    a, b = part(admin, "AAA", "Item a"), part(admin, "AAA", "Item b")
    line(admin, "AAA", left, a, 1)
    line(admin, "AAA", right, b, 1)
    target = part(admin, "CCC", "Gamma shared target")
    for src in (a, b):
        admin.post("/projects/AAA/links", {"type": "instance_of", "source": src, "target": f"CCC:{target}"},
                   expect=201)
    admin.put("/projects/CCC/marking", {"marking": "confidential"})
    url = f"/api/v1/projects/AAA/structure-compare.csv?left={left}&right={right}&match=shared:instance_of"
    got = admin.c.get(url)
    assert got.status_code == 200 and f"CCC:{target}" in got.text  # the far end is in the match column ...
    assert got.headers["x-ariadne-marking"] == "CCC=confidential"  # ... so its project's marking is on the file
    theirs = admin.get("/projects/CCC/audit?action=export.marked&limit=50")  # ... and its trail tells
    assert len(theirs) == 1 and theirs[0]["details"]["kind"] == "structure-compare" and theirs[0]["details"]["items"] == 1
    # negative: without a shared match nothing of CCC is in the file, so nothing is stamped or audited there
    plain = admin.c.get(f"/api/v1/projects/AAA/structure-compare.csv?left={left}&right={right}")
    assert "x-ariadne-marking" not in plain.headers and f"CCC:{target}" not in plain.text
    assert len(admin.get("/projects/CCC/audit?action=export.marked&limit=50")) == 1
    # a reader who cannot read CCC: the far end is not a match, so no stamp and no entry
    ann, _ = make_user("contributor", "AAA", "ann")
    seen = ann.c.get(url)
    assert seen.status_code == 200 and "x-ariadne-marking" not in seen.headers and "CCC" not in seen.text
    assert len(admin.get("/projects/CCC/audit?action=export.marked&limit=50")) == 1


def test_a_shared_far_end_of_a_row_without_a_partner_is_stamped_and_audited_too(admin, make_user):
    """Every row category names its far end in the match column, also ``only_left`` and ``only_right``."""
    for key in ("AAA", "CCC", "DDD"):
        admin.post("/projects", {"key": key, "name": key.title(), "template": "systems_engineering"})
    with_instance_link(admin, "AAA")
    left, right = part(admin, "AAA", "Left", level="product"), part(admin, "AAA", "Right", level="product")
    a, b = part(admin, "AAA", "Item a"), part(admin, "AAA", "Item b")
    line(admin, "AAA", left, a, 1)
    line(admin, "AAA", right, b, 1)
    far = part(admin, "DDD", "Delta far end")
    admin.post("/projects/AAA/links", {"type": "instance_of", "source": a, "target": f"DDD:{far}"}, expect=201)
    admin.put("/projects/DDD/marking", {"marking": "strictly_confidential"})  # b points nowhere: a is only_left
    url = f"/api/v1/projects/AAA/structure-compare.csv?left={left}&right={right}&match=shared:instance_of"
    got = admin.c.get(url)
    assert f"only_left,DDD:{far}" in got.text, got.text
    assert got.headers["x-ariadne-marking"] == "DDD=strictly_confidential"
    theirs = admin.get("/projects/DDD/audit?action=export.marked&limit=50")
    assert len(theirs) == 1 and theirs[0]["details"]["items"] == 1 and "AAA" not in str(theirs)
    ann, _ = make_user("contributor", "AAA", "ann")  # cannot read DDD: the far end is not named, so nothing is stamped
    seen = ann.c.get(url)
    assert "x-ariadne-marking" not in seen.headers and "DDD" not in seen.text
    assert len(admin.get("/projects/DDD/audit?action=export.marked&limit=50")) == 1


# --- sums that do not fit a number ---------------------------------------------------------------------------------


def test_a_sum_that_overflows_is_unknown_and_flagged_not_a_server_error(team, project):
    c = team["contributor"]
    top = part(c, project, "Top", level="product")
    big1 =new_item(c, project, "system_element", "Big 1", fields={"level": "component", "mass_g": 1e308})["key"]
    big2 = new_item(c, project, "system_element", "Big 2", fields={"level": "component", "mass_g": 1e308})["key"]
    small = new_item(c, project, "system_element", "Small", fields={"level": "component", "mass_g": 2})["key"]
    for key in (big1, big2, small):
        line(c, project, top, key, 1)
    res = c.get(f"/projects/{project}/items/{top}/bom")
    assert res["totals"]["mass_g"]["value"] is None  # 2e308 is no number: unknown, never inf
    assert res["totals"]["unit_cost"]["value"] is None
    bigs = {r["title"]: r for r in res["rows"]}
    assert bigs["Big 1"]["rollup"]["mass_g"]["total"] == 1e308 and bigs["Small"]["rollup"]["mass_g"]["total"] == 2
    for fmt in ("csv", "xlsx"):
        out = c.get(f"/projects/{project}/items/{top}/bom.{fmt}")
        assert out.status_code == 200
    text = c.get(f"/projects/{project}/items/{top}/bom.csv").content.decode("utf-8-sig").lower()
    assert "inf" not in text.replace("info", "") and "nan" not in text
    wb = load_workbook(io.BytesIO(c.get(f"/projects/{project}/items/{top}/bom.xlsx").content))
    assert all(not isinstance(cell.value, float) or cell.value == cell.value and abs(cell.value) != float("inf")
               for row in wb["BOM"].iter_rows() for cell in row)


def test_a_quantity_product_that_overflows_does_not_break_the_bom_or_the_compare(team, project):
    c = team["contributor"]
    top = part(c, project, "Top", level="product")
    mid = part(c, project, "Mid", level="module")
    leaf = part(c, project, "Leaf", "PN-9")
    line(c, project, top, mid, 1e200)
    line(c, project, mid, leaf, 1e200)  # 1e400 does not fit a double
    res = c.get(f"/projects/{project}/items/{top}/bom")
    assert next(r for r in res["rows"] if r["key"] == leaf)["total_quantity"] is None
    assert res["leaf_totals"] == [{"key": leaf, "total_quantity": None}]
    other = mfg_root(c, project)
    line(c, project, other, leaf, 1, type_="assembled_from")
    w = {"e": top, "m": other}
    assert "does not fit a number" in compare(c, project, w, expect=422)["error"]["message"]
    c.get(f"/projects/{project}/items/{top}/bom.xlsx")
    d = derive(c, project, top, mode="flat")
    assert any("does not fit a number" in p for p in d["problems"])


def test_an_integer_of_hundreds_of_digits_is_no_value_and_no_server_error(team, project):
    c, m = team["contributor"], team["manager"]
    top = part(c, project, "Top", level="product")
    leaf = new_item(c, project, "system_element", "Leaf", fields={"level": "component"})["key"]
    line(c, project, top, leaf, 1)
    huge = int("9" * 400)
    cfg = m.get(f"/projects/{project}/config")["config"]
    for t in cfg["item_types"]:
        if t["key"] == "system_element":
            t["fields"].append({"key": "count", "label": "Count", "type": "integer"})
    cfg["semantics"]["bom_rollup_fields"] = ["mass_g", "count"]
    cfg["semantics"]["bom_columns"] = ["part_number", "count"]
    assert "error" not in m.put(f"/projects/{project}/config", {"config": cfg}, expect=(200, 422))
    patched = c.patch(f"/projects/{project}/items/{leaf}", {"fields": {"count": huge}}, expect=(200, 422))
    if "error" in patched:  # a field that cannot hold it at all is just as good
        pytest.skip(f"the field refuses an integer that large: {patched['error']['message']}")
    res = c.get(f"/projects/{project}/items/{top}/bom")
    assert res["totals"]["count"]["value"] is None and res["totals"]["count"]["incomplete_lines"] == 1
    for fmt in ("csv", "xlsx"):
        assert c.get(f"/projects/{project}/items/{top}/bom.{fmt}").status_code == 200


def test_the_compare_page_can_be_hidden_from_the_navigation(team, project):
    m = team["manager"]
    res = set_config(m, project, lambda cfg: cfg.update(hidden_pages=["structure-compare"]))
    assert "error" not in res
    assert m.get(f"/projects/{project}/config")["config"]["hidden_pages"] == ["structure-compare"]
    res = set_config(m, project, lambda cfg: cfg.update(hidden_pages=["structure-comparison"]))
    assert res["error"]["message"] == "Invalid configuration"
