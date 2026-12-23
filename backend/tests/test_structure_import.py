"""Structure import: a parts list from a spreadsheet becomes a multi-level structure with quantities, and the BOM
export reads back unchanged; moving a line keeps its quantity, unit, find number, effectivity and applicability."""

from __future__ import annotations

import io

from openpyxl import Workbook
from sqlalchemy import func, select

from almlight.modules.audit.models import AuditEntry
from almlight.modules.integrations.models import OutboxEvent
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.notifications.models import Notification
from tests.conftest import new_item

FILE = (
    "level,key,type,title,line.quantity,line.unit,line.find_number\n"
    "1,#a,system_element,Assembly A,2,pcs,10\n"
    "2,#b,system_element,Board,3,pcs,20\n"
    "3,#c,system_element,Capacitor,4,pcs,30\n"
    "2,#d,system_element,Housing,1,pcs,40\n"
    "1,#e,system_element,Cable,5,m,50\n"
)


def upload(api, project, content, *, parent=None, dry=True, name="parts.csv", expect=200, **form):
    data = {"dry_run": "true" if dry else "false", **form}
    if parent:
        data["parent"] = parent
    raw = content if isinstance(content, bytes) else content.encode()
    return api.post(f"/projects/{project}/import", files={"file": (name, io.BytesIO(raw), "text/csv")}, data=data,
                    expect=expect)


def root(c, project, title="Product"):
    return new_item(c, project, "system_element", title, fields={"level": "product"})["key"]


def stats(db):
    db.rollback()  # a fresh read of what the API committed
    return tuple(db.execute(select(func.count()).select_from(m)).scalar_one() for m in (Item, Link, AuditEntry,
                                                                                         OutboxEvent, Notification))


def errors(res):
    return [r for r in res["results"] if r["action"] == "error"]


def bom(c, project, key):
    return c.get(f"/projects/{project}/items/{key}/bom")


def with_second_structural_type(manager, project):
    """`contains` no longer starts at a function; `contains_plain` (no attributes) does."""
    cfg = manager.get(f"/projects/{project}/config")["config"]
    contains = next(lt for lt in cfg["link_types"] if lt["key"] == "contains")
    contains["sources"] = [s for s in contains["sources"] if s != "function"]
    cfg["link_types"].append({"key": "contains_plain", "label": "contains (plain)", "reverse_label": "part of",
                              "structural": True, "acyclic": True, "sources": ["function"],
                              "targets": ["system_element"]})
    manager.put(f"/projects/{project}/config", {"config": cfg})


# --- the tree and its totals ---------------------------------------------------------------------------------------


def test_level_file_builds_the_tree_and_the_totals_match_a_hand_calculation(team, project):
    c = team["contributor"]
    top = root(c, project)
    dry = upload(c, project, FILE, parent=top)
    assert dry["dry_run"] is True and dry["applied"] is False and dry["lines"] == 5
    assert dry["summary"] == {"created": 5, "links": 5}
    res = upload(c, project, FILE, parent=top, dry=False)
    assert res["applied"] is True and res["lines"] == 5, res
    rows = bom(c, project, top)["rows"]
    assert [(r["level"], r["title"]) for r in rows] == [(1, "Assembly A"), (2, "Board"), (3, "Capacitor"),
                                                        (2, "Housing"), (1, "Cable")]
    by_title = {r["title"]: r for r in rows}
    # hand calculation: A 2 x board 3 x capacitor 4 = 24; A 2 x housing 1 = 2; cable 5
    assert by_title["Capacitor"]["total_quantity"] == 24 and by_title["Housing"]["total_quantity"] == 2
    assert by_title["Cable"]["total_quantity"] == 5 and by_title["Cable"]["unit"] == "m"
    assert by_title["Board"]["find_number"] == "20" and by_title["Assembly A"]["quantity"] == 2
    leaf = {t["key"]: t["total_quantity"] for t in bom(c, project, top)["leaf_totals"]}
    assert sorted(leaf.values()) == [2, 5, 24]


def test_parent_column_with_local_keys_and_a_default_parent(team, project):
    c = team["contributor"]
    top = root(c, project)
    text = ("key,type,title,parent,line.quantity\n"
            "#asm,system_element,Assembly,,2\n"
            "#part,system_element,Part,#asm,6\n"
            "#late,system_element,Defined before its parent row,#last,1\n"
            "#last,system_element,Parent defined further down,,1\n")
    res = upload(c, project, text, parent=top, dry=False)
    assert res["applied"] is True, res
    rows = {r["title"]: r for r in bom(c, project, top)["rows"]}
    assert rows["Part"]["level"] == 2 and rows["Part"]["total_quantity"] == 12
    assert rows["Defined before its parent row"]["level"] == 2


def test_a_repeated_local_key_is_one_item_with_two_parents(team, project):
    c = team["contributor"]
    top = root(c, project)
    text = FILE.replace("2,#d,system_element,Housing,1,pcs,40\n",
                        "2,#d,system_element,Housing,1,pcs,40\n3,#c,system_element,Capacitor,8,pcs,31\n")
    res = upload(c, project, text, parent=top, dry=False)
    assert res["applied"] is True, res
    items = c.get(f"/projects/{project}/items?type=system_element&q=Capacitor")["items"]
    assert len(items) == 1
    used = c.get(f"/projects/{project}/items/{items[0]['key']}/where-used")
    assert len(used["direct_parents"]) == 2
    caps = [r for r in bom(c, project, top)["rows"] if r["title"] == "Capacitor"]
    assert sorted(r["total_quantity"] for r in caps) == [16, 24]  # 2 x 3 x 4 and 2 x 1 x 8
    assert [r["action"] for r in res["results"]].count("created") == 5


def test_same_local_key_with_another_title_is_refused(team, project):
    c = team["contributor"]
    top = root(c, project)
    text = FILE + "1,#c,system_element,Something else,1,pcs,\n"
    res = upload(c, project, text, parent=top, dry=False)
    assert res["applied"] is False and errors(res)[0]["row"] == 7 and "earlier row" in errors(res)[0]["error"]


# --- refusals, always with the row ----------------------------------------------------------------------------------


def test_a_level_jump_is_refused_with_the_row_number_and_nothing_is_applied(team, project, db):
    c = team["contributor"]
    top = root(c, project)
    before = stats(db)
    text = ("level,key,type,title,line.quantity\n1,#a,system_element,A,1\n3,#b,system_element,B,1\n")
    res = upload(c, project, text, parent=top, dry=False)
    assert res["applied"] is False
    err = errors(res)
    assert [e["row"] for e in err] == [3] and err[0]["code"] == "level_jump" and "skipped" in err[0]["error"]
    assert stats(db) == before
    first = upload(c, project, "level,type,title\n2,system_element,A\n", parent=top)
    assert errors(first)[0]["row"] == 2 and "must be level 1" in errors(first)[0]["error"]


def test_level_and_parent_columns_together_are_refused(team, project):
    c = team["contributor"]
    top = root(c, project)
    text = "level,parent,key,type,title\n1,,#a,system_element,A\n"
    err = upload(c, project, text, parent=top, expect=422)
    assert err["error"]["details"]["reason"] == "level_and_parent"


def test_an_unknown_line_column_is_refused(team, project):
    c = team["contributor"]
    top = root(c, project)
    err = upload(c, project, "level,type,title,line.colour\n1,system_element,A,red\n", parent=top, expect=422)
    assert err["error"]["details"]["columns"] == ["line.colour"] and "line.quantity" in err["error"]["message"]


def test_a_negative_quantity_and_a_unit_outside_the_options_are_refused_per_row(team, project):
    c = team["contributor"]
    top = root(c, project)
    text = ("level,type,title,line.quantity,line.unit\n"
            "1,system_element,Fine,1,pcs\n"
            "1,system_element,Negative,-1,pcs\n"
            "1,system_element,Odd unit,1,boxes\n"
            "1,system_element,Not a number,many,pcs\n")
    res = upload(c, project, text, parent=top, dry=False)
    assert res["applied"] is False
    assert [e["row"] for e in errors(res)] == [3, 4, 5]
    assert set(errors(res)[0]["details"]["fields"]) == {"quantity"}
    assert set(errors(res)[1]["details"]["fields"]) == {"unit"}
    assert bom(c, project, top)["rows"] == []


def test_a_decimal_comma_is_read_as_a_number(team, project):
    c = team["contributor"]
    top = root(c, project)
    res = upload(c, project, "level;type;title;line.quantity\n1;system_element;Cable;2,5\n", parent=top, dry=False)
    assert res["applied"] is True and bom(c, project, top)["rows"][0]["quantity"] == 2.5


def test_a_structure_needs_a_parent_that_exists_and_a_structural_link_type(team, project):
    c = team["contributor"]
    top = root(c, project)
    no_parent = upload(c, project, FILE, expect=422)
    assert no_parent["error"]["details"]["reason"] == "parent_required"
    upload(c, project, FILE, parent="SE-999", expect=422)
    bad_link = upload(c, project, FILE, parent=top, structure_link="satisfies", expect=422)
    assert "not a structural link type" in bad_link["error"]["message"]
    upload(c, project, FILE, parent=top, structure_link="contains")  # explicit and structural: fine


def test_a_line_cannot_stand_twice_below_the_same_parent_and_cycles_are_refused(team, project):
    c = team["contributor"]
    top = root(c, project)
    twice = "level,key,type,title\n1,#a,system_element,A\n1,#a,system_element,A\n"
    res = upload(c, project, twice, parent=top)
    assert errors(res)[0]["row"] == 3 and "already a line" in errors(res)[0]["error"]
    loop = "key,type,title,parent\n#a,system_element,A,#b\n#b,system_element,B,#a\n"
    res = upload(c, project, loop, parent=top)
    assert any("cycle" in e["error"] for e in errors(res))


# --- keys: local, existing, foreign ---------------------------------------------------------------------------------


def test_a_local_key_never_touches_an_existing_item(team, project):
    c = team["contributor"]
    top = root(c, project)
    existing = new_item(c, project, "system_element", "Existing part", fields={"level": "component"})
    version = c.get(f"/projects/{project}/items/{existing['key']}")["version"]
    text = f"level,key,type,title,line.quantity\n1,#{existing['key']},system_element,Clash,1\n"
    res = upload(c, project, text, parent=top, dry=False)
    assert res["applied"] is True and res["results"][0]["action"] == "created"
    assert res["results"][0]["key"] != existing["key"]
    kept = c.get(f"/projects/{project}/items/{existing['key']}")
    assert kept["title"] == "Existing part" and kept["version"] == version
    # without the '#' the same cell is a reference to the existing item (and may update it)
    plain = f"level,key,type,title,line.quantity\n1,{existing['key']},system_element,Existing part,2\n"
    res = upload(c, project, plain, parent=top, dry=False)
    assert res["results"][0]["key"] == existing["key"] and res["results"][0]["action"] == "updated"  # new line
    assert c.get(f"/projects/{project}/items/{existing['key']}")["version"] == version  # item itself untouched


def other_project(admin, make_user, team):
    admin.post("/projects", {"key": "OT", "name": "Other", "template": "systems_engineering"})
    part = new_item(admin, "OT", "system_element", "Shared part", fields={"level": "component"})
    return part["key"]


def test_a_reference_into_a_project_the_user_cannot_read_is_a_not_found_like_any_other(team, project, admin,
                                                                                         make_user):
    c = team["contributor"]
    top = root(c, project)
    part = other_project(admin, make_user, team)
    outsider_errors = []
    for ref in (f"OT:{part}", "OT:SE-999", f"NOPE:{part}"):
        res = upload(c, project, f"level,key,line.quantity\n1,{ref},2\n", parent=top)
        (err,) = errors(res)
        outsider_errors.append({**err, "error": err["error"].replace(ref, "REF"), "key": None})
    assert outsider_errors[0] == outsider_errors[1] == outsider_errors[2]
    assert outsider_errors[0]["code"] == "validation_failed" and "not found" in outsider_errors[0]["error"]
    # a member who can read the other project gets a reference-only line
    admin.put("/projects/OT/members", {"user_id": team["users"]["contributor"]["id"], "role": "viewer"})
    res = upload(c, project, f"level,key,line.quantity,title\n1,OT:{part},2,ignored title\n", parent=top, dry=False)
    assert res["applied"] is True and res["lines"] == 1, res
    row = bom(c, project, top)["rows"][0]
    assert row["project"] == "OT" and row["key"] == part and row["total_quantity"] == 2
    assert admin.get(f"/projects/OT/items/{part}")["title"] == "Shared part"  # never written
    # nothing can be placed below a reference
    deeper = f"level,key,type,title\n1,OT:{part},,\n2,#x,system_element,Below\n"
    res = upload(c, project, deeper, parent=top)
    assert any("another project" in e["error"] for e in errors(res))


# --- all or nothing, dry run ----------------------------------------------------------------------------------------


def test_a_frozen_parent_refuses_and_nothing_is_applied(team, project, db):
    c = team["contributor"]
    top = root(c, project)
    c.post(f"/projects/{project}/items/{top}/transitions/freeze", {})
    before = stats(db)
    res = upload(c, project, FILE, parent=top, dry=False)
    assert res["applied"] is False
    assert {e["code"] for e in errors(res)} == {"locked"} and any(e["row"] == 2 for e in errors(res))
    assert stats(db) == before


def test_a_dry_run_writes_audits_and_notifies_nothing(team, project, db):
    c, v = team["contributor"], team["viewer"]
    top = root(c, project)
    v.put(f"/projects/{project}/items/{top}/watch")
    before = stats(db)
    res = upload(c, project, FILE, parent=top)  # dry run is the default
    assert res["dry_run"] is True and res["summary"]["created"] == 5
    assert stats(db) == before
    assert v.get("/notifications")["unread"] == 0
    assert bom(c, project, top)["rows"] == []


def test_a_viewer_cannot_import_a_structure(team, project):
    v = team["viewer"]
    top = root(team["contributor"], project)
    upload(v, project, FILE, parent=top, expect=403)
    upload(v, project, FILE, parent=top, dry=False, expect=403)


# --- export and re-import -------------------------------------------------------------------------------------------


def test_export_and_import_again_is_unchanged_csv_and_xlsx(team, project):
    c = team["contributor"]
    top = root(c, project)
    upload(c, project, FILE, parent=top, dry=False)
    p = f"/projects/{project}/items/{top}"
    csv_bytes = c.get(f"{p}/bom.csv").content
    header = csv_bytes.decode("utf-8-sig").splitlines()[0].split(",")
    assert header[:8] == ["level", "key", "type", "title", "line.find_number", "line.quantity", "line.unit",
                          "line.effective_from"]
    res = upload(c, project, csv_bytes, parent=top)
    assert res["summary"] == {"unchanged": 5} and res["lines"] == 5 and not errors(res), res
    res = upload(c, project, c.get(f"{p}/bom.xlsx").content, parent=top, name="bom.xlsx")
    assert res["summary"] == {"unchanged": 5} and not errors(res), res


def test_a_round_trip_with_a_shared_part_effectivity_and_a_reference_is_unchanged(team, project, admin):
    c = team["contributor"]
    top = root(c, project)
    part = other_project(admin, None, team)
    admin.put("/projects/OT/members", {"user_id": team["users"]["contributor"]["id"], "role": "viewer"})
    text = (FILE.replace("2,#d,system_element,Housing,1,pcs,40\n",
                         "2,#d,system_element,Housing,1,pcs,40\n3,#c,system_element,Capacitor,8,pcs,31\n")
            .replace("line.find_number\n", "line.find_number,line.effective_from,line.applicability\n", 1)
            .replace(",10\n", ",10,2026-01-01,EU\n", 1))
    text += f"1,OT:{part},,,1,pcs,60,,\n"
    first = upload(c, project, text, parent=top, dry=False)
    assert first["applied"] is True, first
    out = c.get(f"/projects/{project}/items/{top}/bom.csv").content
    assert f"OT:{part}".encode() in out and b"2026-01-01" in out and b",EU," in out
    res = upload(c, project, out, parent=top)
    assert not errors(res) and set(res["summary"]) == {"unchanged"}, res


def test_reimporting_new_quantities_changes_the_lines_not_the_items(team, project):
    c = team["contributor"]
    top = root(c, project)
    upload(c, project, FILE, parent=top, dry=False)
    keys = {r["title"]: r["key"] for r in bom(c, project, top)["rows"]}
    changed = (f"level,key,line.quantity\n1,{keys['Assembly A']},5\n2,{keys['Board']},3\n")
    res = upload(c, project, changed, parent=top, dry=False)
    assert res["applied"] is True and res["summary"] == {"updated": 1, "unchanged": 1, "links": 1}, res
    rows = {r["title"]: r for r in bom(c, project, top)["rows"]}
    assert rows["Assembly A"]["quantity"] == 5 and rows["Capacitor"]["total_quantity"] == 60
    assert rows["Assembly A"]["unit"] == "pcs"  # a column the file does not have is left alone


# --- a moved line keeps its data ----------------------------------------------------------------------------------


def test_a_moved_line_keeps_quantity_unit_find_number_effectivity_and_applicability(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    top, a, b = root(c, project), root(c, project, "A"), root(c, project, "B")
    part = new_item(c, project, "system_element", "Part", fields={"level": "component"})["key"]
    for parent in (a, b):
        c.post(f"{p}/links", {"type": "contains", "source": top, "target": parent})
    attrs = {"quantity": 3, "unit": "pcs", "find_number": "10", "effective_from": "2026-01-01"}
    c.post(f"{p}/links", {"type": "contains", "source": a, "target": part, "attributes": attrs, "applicability": "EU"})
    c.post(f"{p}/items/{part}/move", {"parent": b})
    line = next(lk for lk in c.get(f"{p}/items/{part}/links") if lk["type"] == "contains"
                and lk["direction"] == "incoming")
    assert line["other"]["key"] == b
    assert line["attributes"] == attrs and line["applicability"] == "EU"
    assert [r["total_quantity"] for r in bom(c, project, top)["rows"] if r["key"] == part] == [3]


def test_a_move_to_a_link_type_without_the_attributes_is_refused(team, project):
    c, m = team["contributor"], team["manager"]
    p = f"/projects/{project}"
    top = root(c, project)
    part = new_item(c, project, "system_element", "Part", fields={"level": "component"})["key"]
    function = new_item(c, project, "function", "Provide power")["key"]
    c.post(f"{p}/links", {"type": "contains", "source": top, "target": part,
                          "attributes": {"quantity": 2, "find_number": "10"}})
    with_second_structural_type(m, project)
    err = c.post(f"{p}/items/{part}/move", {"parent": function}, expect=422)
    assert "find_number" in err["error"]["message"] and "quantity" in err["error"]["message"]
    still = [r["key"] for r in bom(c, project, top)["rows"]]
    assert still == [part]  # refused: the line is where it was, with its values
    assert bom(c, project, top)["rows"][0]["quantity"] == 2
    # a line without values may move to that type
    bare = new_item(c, project, "system_element", "Bare", fields={"level": "component"})["key"]
    c.post(f"{p}/links", {"type": "contains", "source": top, "target": bare})
    c.post(f"{p}/items/{bare}/move", {"parent": function})
    assert c.get(f"{p}/items/{function}/links")[0]["type"] == "contains_plain"


def test_a_move_by_a_viewer_is_refused(team, project):
    c, v = team["contributor"], team["viewer"]
    top, other = root(c, project), root(c, project, "Other")
    part = new_item(c, project, "system_element", "Part", fields={"level": "component"})["key"]
    c.post(f"/projects/{project}/links", {"type": "contains", "source": top, "target": part})
    v.post(f"/projects/{project}/items/{part}/move", {"parent": other}, expect=403)


# --- the generic table import keeps working -------------------------------------------------------------------------


def test_an_item_table_with_a_level_field_is_still_an_item_table(team, project):
    c = team["contributor"]
    text = "key,type,title,level\n,system_element,Plain,component\n"
    res = upload(c, project, text, dry=False)
    assert res["applied"] is True and res["lines"] == 0 and res["summary"] == {"created": 1}
    wb = Workbook()
    wb.active.append(["level", "type", "title", "line.quantity"])
    wb.active.append([1, "system_element", "From Excel", 2])
    buf = io.BytesIO()
    wb.save(buf)
    top = root(c, project)
    res = upload(c, project, buf.getvalue(), parent=top, name="p.xlsx", dry=False)
    assert res["applied"] is True and bom(c, project, top)["rows"][0]["quantity"] == 2


# --- gate additions: limits, link-type pairs, empty cells, foreign parents -----------------------------------------


def test_more_than_20000_rows_are_refused_and_nothing_is_written(team, project, db):
    c = team["contributor"]
    top = root(c, project)
    before = stats(db)
    big = "level,type,title\n" + "1,system_element,Part\n" * 20_001
    res = upload(c, project, big, parent=top, dry=False, expect=422)
    assert res["error"]["code"] == "validation_failed" and "20000" in res["error"]["message"]
    assert stats(db) == before


def test_a_row_the_structural_link_type_does_not_allow_below_the_parent_is_refused(team, project, db):
    c = team["contributor"]
    top = root(c, project)
    before = stats(db)
    # `contains` allows system_element -> system_element, but never system_element -> risk
    text = "level,type,title\n1,system_element,Fine\n1,risk,A risk is not a part\n"
    res = upload(c, project, text, parent=top, dry=False)
    assert res["applied"] is False and [e["row"] for e in errors(res)] == [3], res
    assert stats(db) == before
    assert bom(c, project, top)["rows"] == []


def test_an_empty_line_cell_leaves_the_attribute_as_it_is(team, project):
    c = team["contributor"]
    top = root(c, project)
    upload(c, project, FILE, parent=top, dry=False)
    keys = {r["title"]: r["key"] for r in bom(c, project, top)["rows"]}
    res = upload(c, project, f"level,key,line.quantity,line.unit\n1,{keys['Assembly A']},,\n", parent=top, dry=False)
    assert res["applied"] is True and res["summary"] == {"unchanged": 1}, res
    row = next(r for r in bom(c, project, top)["rows"] if r["title"] == "Assembly A")
    assert row["quantity"] == 2 and row["unit"] == "pcs"


def test_a_parent_that_lives_in_another_project_is_not_found(team, project, admin, make_user):
    c = team["contributor"]
    foreign = other_project(admin, make_user, team)  # an element of project OT, not of this one
    only_ot = new_item(admin, "OT", "function", "Only in OT")["key"]
    assert only_ot not in {i["key"] for i in c.get(f"/projects/{project}/items?limit=200")["items"]}
    answers = []
    for parent in (only_ot, f"OT:{foreign}", "FN-9999"):  # a foreign key, a prefixed one, one that exists nowhere
        res = upload(c, project, FILE, parent=parent, expect=422)  # an unknown parent is a validation error here
        answers.append(res["error"]["message"].replace(parent, "P"))
    assert answers[0] == answers[2] == "parent 'P' not found" and "not found" in answers[1], answers
    # and a plain key of the other project in a cell is just as unknown here: it is never matched to that item
    top = root(c, project)
    res = upload(c, project, f"level,key,type,title,line.quantity\n1,{only_ot},function,Hijacked,1\n", parent=top,
                 dry=False)
    # as for any item import a key that does not exist here makes a new item of this project; the other one is not hit
    assert res["applied"] is True and not errors(res), res
    assert admin.get(f"/projects/OT/items/{only_ot}")["version"] == "A.1"
    assert admin.get(f"/projects/OT/items/{only_ot}")["title"] == "Only in OT"  # never written from this project


# --- a move reaches only the lines of its own project ---------------------------------------------------------------


def two_projects_with_a_reference(admin, make_user, team):
    """OT holds part and the parents A and B; PX (the team's project) has a reference line to the part with its own
    quantity and find number. Returns the OT contributor, the keys, and what PX's line looks like."""
    admin.post("/projects", {"key": "OT", "name": "Other", "template": "systems_engineering"})
    ot, _ = make_user("contributor", "OT", "otto")
    keys = {n: new_item(admin, "OT", "system_element", n, fields={"level": "module"})["key"]
            for n in ("A", "B", "part")}
    admin.put("/projects/OT/members", {"user_id": team["users"]["contributor"]["id"], "role": "viewer"})
    c = team["contributor"]
    top = root(c, "PX")
    text = f"level,key,line.quantity,line.find_number\n1,OT:{keys['part']},7,PX-FIND-77\n"
    assert upload(c, "PX", text, parent=top, dry=False)["applied"] is True
    return ot, keys, top


def new_rows(db, before_audit, before_outbox):
    db.rollback()
    audit = [a for a in db.execute(select(AuditEntry)).scalars() if a.id not in before_audit]
    outbox = [o for o in db.execute(select(OutboxEvent)).scalars() if o.id not in before_outbox]
    return audit, outbox


def snapshot_ids(db):
    db.rollback()
    return ({a for (a,) in db.execute(select(AuditEntry.id))}, {o for (o,) in db.execute(select(OutboxEvent.id))})


def test_a_move_in_another_project_leaves_a_reference_line_alone(team, project, admin, make_user, db):
    import json

    ot, keys, top = two_projects_with_a_reference(admin, make_user, team)
    # the part has no line in OT yet: moving it must not pick up PX's line
    audit0, outbox0 = snapshot_ids(db)
    ot.post(f"/projects/OT/items/{keys['part']}/move", {"parent": keys["B"]})
    line = next(lk for lk in ot.get(f"/projects/OT/items/{keys['part']}/links") if lk["direction"] == "incoming"
                and lk["type"] == "contains" and "key" in lk["other"])  # PX's line shows redacted
    assert line["other"]["key"] == keys["B"] and line["attributes"] == {} and line["applicability"] is None
    audit, outbox = new_rows(db, audit0, outbox0)
    assert audit and outbox
    assert all(a.project_id != team_project_id(db, project) for a in audit)
    text = json.dumps([[a.summary, a.details, a.related_ids] for a in audit] + [o.payload for o in outbox],
                      default=str)
    assert "PX-FIND-77" not in text and "PX" not in text
    # PX's line is untouched
    rows = bom(team["contributor"], project, top)["rows"]
    assert [(r["key"], r["quantity"], r["find_number"]) for r in rows] == [(keys["part"], 7, "PX-FIND-77")]


def test_an_item_with_a_parent_in_its_project_and_a_reference_elsewhere_still_moves(team, project, admin,
                                                                                    make_user, db):
    ot, keys, top = two_projects_with_a_reference(admin, make_user, team)
    ot.post("/projects/OT/links", {"type": "contains", "source": keys["A"], "target": keys["part"],
                                   "attributes": {"quantity": 3, "find_number": "OT-10"}})
    ot.post(f"/projects/OT/items/{keys['part']}/move", {"parent": keys["B"]})  # no "several parents" refusal
    line = next(lk for lk in ot.get(f"/projects/OT/items/{keys['part']}/links") if lk["direction"] == "incoming"
                and lk["type"] == "contains" and "key" in lk["other"])  # PX's line shows redacted
    assert line["other"]["key"] == keys["B"] and line["attributes"] == {"quantity": 3, "find_number": "OT-10"}
    rows = bom(team["contributor"], project, top)["rows"]
    assert [(r["quantity"], r["find_number"]) for r in rows] == [(7, "PX-FIND-77")]


def test_a_link_of_another_project_cannot_be_changed_or_removed_through_the_service(team, project, admin,
                                                                                   make_user, db):
    import pytest

    from almlight.core.errors import NotFound
    from almlight.modules.identity.models import User
    from almlight.modules.links import service as links_svc
    from almlight.modules.projects.models import Project

    ot, keys, top = two_projects_with_a_reference(admin, make_user, team)
    db.rollback()
    px_line = db.execute(select(Link).where(Link.project_id == team_project_id(db, project),
                                            Link.deleted_at.is_(None))).scalars().one()
    other = db.execute(select(Project).where(Project.key == "OT")).scalar_one()
    actor = db.execute(select(User).where(User.username == "otto")).scalar_one()
    with pytest.raises(NotFound):
        links_svc.delete_link(db, other, actor, px_line)
    with pytest.raises(NotFound):
        links_svc.update_link(db, other, actor, px_line, attributes={"quantity": 1})
    db.rollback()
    assert db.get(Link, px_line.id).deleted_at is None and db.get(Link, px_line.id).attributes["quantity"] == 7


def team_project_id(db, key):
    from almlight.modules.projects.models import Project

    return db.execute(select(Project.id).where(Project.key == key)).scalar_one()


# --- a line the exporting reader could not name -----------------------------------------------------------------------


HIDDEN = ("level,project,key,type,title,line.quantity\n"
          "1,,#a,system_element,Assembly A,1\n"
          "2,,#b,system_element,Board,1\n"
          "3,,#c,system_element,Capacitor,1\n"
          "3,OT,,,,1\n"                                      # a hidden line where a sibling of the capacitor stands
          "4,,#d,system_element,Below the hidden line,1\n")


def test_a_line_below_a_hidden_line_is_refused_instead_of_attaching_to_the_line_before_it(team, project, db):
    c = team["contributor"]
    top = root(c, project)
    res = upload(c, project, HIDDEN, parent=top)
    (err,) = errors(res)
    assert err["row"] == 6 and err["code"] == "parent_refused" and err["key"] == "#D"
    assert "hidden_line_skipped" in str(res["warnings"]) and res["applied"] is False
    before = stats(db)
    assert upload(c, project, HIDDEN, parent=top, dry=False)["applied"] is False and stats(db) == before
    assert c.get(f"/projects/{project}/items?q=Below")["total"] == 0  # not attached to the capacitor, not created


def test_a_hidden_line_leaves_its_level_to_the_lines_that_follow(team, project):
    """The refusal is only for what stands *below* the hidden line; its siblings and the next branch are fine."""
    c = team["contributor"]
    top = root(c, project)
    fine = HIDDEN.replace("4,,#d,system_element,Below the hidden line,1\n",
                          "3,,#d,system_element,Sibling of the hidden line,1\n"
                          "1,,#e,system_element,Next assembly,1\n"
                          "2,,#f,system_element,Below the next assembly,1\n")
    res = upload(c, project, fine, parent=top, dry=False)
    assert not errors(res) and res["applied"] is True, res
    rows = {r["title"]: r["level"] for r in bom(c, project, top)["rows"]}
    assert rows["Sibling of the hidden line"] == 3 and rows["Below the next assembly"] == 2
    # a hidden line deeper than its predecessor refuses its own children too
    deeper = HIDDEN.replace("3,OT,,,,1\n", "4,OT,,,,1\n").replace("4,,#d", "5,,#d")
    (err,) = errors(upload(c, project, deeper, parent=top))
    assert err["code"] == "parent_refused"
