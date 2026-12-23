"""ERP handover: released part masters, BOM and routing as files with a column mapping, a delta against a baseline, and
the ERP's material numbers back (docs/17, section "ERP handover")."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from almlight.modules.audit.models import AuditEntry
from almlight.modules.integrations.models import ExternalRef
from almlight.modules.items.models import Item
from tests.conftest import approve, new_item

# --- a small product: a coffee machine, three levels, released ------------------------------------------------------


def part(api, project, title, pn=None, level="component", type_="system_element", **fields):
    values = {"level": level, **({"part_number": pn} if pn else {}), **fields}
    return new_item(api, project, type_, title, fields=values)["key"]


def line(api, project, src, dst, qty=None, type_="contains", **attrs):
    attributes = {**({"quantity": qty} if qty is not None else {}), **attrs}
    return api.post(f"/projects/{project}/links", {"type": type_, "source": src, "target": dst,
                                                   "attributes": attributes}, expect=201)


def release(team, project, keys):
    c, r = team["contributor"], team["reviewer"]
    for k in keys:
        c.post(f"/projects/{project}/items/{k}/transitions/freeze", {})
        approve(k, project, c, r, transition="release")


def machine(team, project, released=True):
    """R (machine) - A (brew unit, find 10), H (housing, find 20); A - W (pump), S (seal x 4), T (tube x 0.5 m).
    M (manufacturing structure of the machine): W x 2, S x 8, and two operations of M and one of W."""
    c = team["contributor"]
    w = {"r": part(c, project, "Coffee machine", level="product"), "a": part(c, project, "Brew unit", level="module"),
         "h": part(c, project, "Housing", "PN-300", supplier="Acme Plastics", mass_g=450),
         "w": part(c, project, "Water pump", "PN-200", mass_g=120), "s": part(c, project, "Seal", "PN-201"),
         "t": part(c, project, "Tube", "PN-202")}
    line(c, project, w["r"], w["a"], 1, find_number="10")
    line(c, project, w["r"], w["h"], 1, find_number="20")
    line(c, project, w["a"], w["w"], 1, find_number="10")
    line(c, project, w["a"], w["s"], 4)
    line(c, project, w["a"], w["t"], 0.5, unit="m")
    w["m"] = new_item(c, project, "manufacturing_assembly", "Machine line", fields={"level": "product"})["key"]
    line(c, project, w["m"], w["w"], 2, type_="assembled_from")
    line(c, project, w["m"], w["s"], 8, type_="assembled_from")
    w["o1"] = new_item(c, project, "operation", "Press seals", fields={
        "sequence": 20, "work_center": "WC-PRESS", "setup_time": 10, "run_time": 0.5})["key"]
    w["o2"] = new_item(c, project, "operation", "Assemble pump", fields={
        "sequence": 10, "work_center": "WC-ASM", "setup_time": 5, "run_time": 2.25})["key"]
    w["o3"] = new_item(c, project, "operation", "Test pump", fields={"sequence": 10, "work_center": "WC-TEST"})["key"]
    line(c, project, w["m"], w["o1"], type_="has_operation")
    line(c, project, w["m"], w["o2"], type_="has_operation")
    line(c, project, w["w"], w["o3"], type_="has_operation")
    if released:
        release(team, project, [v for v in w.values()])
    return w


def export(api, project, root, expect=200, **body):
    return api.post(f"/projects/{project}/connectors/erp/export", {"root": root, **body}, expect=expect)


def unzip(resp):
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def table(raw: bytes, delimiter=","):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8")), delimiter=delimiter))


def pick(rows, *columns):
    return [tuple(r[c] for c in columns) for r in rows]


def audit_actions(db):
    db.rollback()
    return [a for (a,) in db.execute(select(AuditEntry.action).order_by(AuditEntry.id)).all()]


def count(db, model):
    db.rollback()
    return db.execute(select(func.count()).select_from(model)).scalar_one()


# --- the happy export ------------------------------------------------------------------------------------------------


def test_materials_and_bom_of_three_levels_match_the_hand_made_expectation(team, project):
    c = team["contributor"]
    w = machine(team, project)
    files = unzip(export(c, project, w["r"]))
    assert sorted(files) == ["bom.csv", "manifest.json", "materials.csv", "routing.csv"]  # the pump has an operation
    materials = table(files["materials.csv"])
    assert list(materials[0]) == ["Material", "Ariadne key", "Description", "Type", "Revision", "State", "Base unit",
                                  "Part number", "Supplier", "Mass [g]"]
    assert pick(materials, "Material", "Description", "Base unit", "Part number", "Supplier", "Mass [g]") == [
        (w["r"], "Coffee machine", "pcs", "", "", ""), (w["a"], "Brew unit", "pcs", "", "", ""),
        (w["w"], "Water pump", "pcs", "PN-200", "", "120"), (w["s"], "Seal", "pcs", "PN-201", "", ""),
        (w["t"], "Tube", "m", "PN-202", "", ""), (w["h"], "Housing", "pcs", "PN-300", "Acme Plastics", "450")]
    assert {m["State"] for m in materials} == {"Released"} and {m["Revision"] for m in materials} == {"A"}
    bom = table(files["bom.csv"])
    assert list(bom[0]) == ["Parent", "Position", "Component", "Quantity", "Unit", "Valid from", "Valid to",
                            "Parent Ariadne key", "Component Ariadne key"]
    assert pick(bom, "Parent", "Position", "Component", "Quantity", "Unit") == [
        (w["r"], "10", w["a"], "1", "pcs"), (w["r"], "20", w["h"], "1", "pcs"),   # find numbers
        (w["a"], "10", w["w"], "1", "pcs"), (w["a"], "20", w["s"], "4", "pcs"),   # 10 given, 20 and 30 numbered
        (w["a"], "30", w["t"], "0.5", "m")]
    manifest = json.loads(files["manifest.json"])
    assert manifest["counts"] == {"materials": 6, "bom_lines": 5, "routing_operations": 1}
    assert manifest["root"]["key"] == w["r"] and manifest["view"] == "engineering" and manifest["baseline"] is None
    assert manifest["routing"] == "included" and manifest["project"] == project
    assert pick(table(files["routing.csv"]), "Assembly", "Operation number", "Work center") == [
        (w["w"], "10", "WC-TEST")]
    bare = unzip(export(c, project, w["h"]))                       # a part without operations: no routing file
    assert "routing.csv" not in bare and json.loads(bare["manifest.json"])["routing"].startswith("omitted: no operations")
    assert manifest["ariadne_version"] and manifest["generated_at"] and manifest["unreleased"] == []


def test_the_sap_like_preset_has_its_own_headings(team, project):
    c = team["contributor"]
    w = machine(team, project)
    files = unzip(export(c, project, w["r"], preset="sap_like"))
    materials = table(files["materials.csv"])
    assert list(materials[0]) == ["Material", "Ariadne Key", "Material Type", "Material Description",
                                  "Base Unit of Measure", "Old Material Number", "Gross Weight", "Weight Unit",
                                  "Revision Level"]
    assert pick(materials, "Material", "Material Description", "Old Material Number", "Gross Weight",
                "Weight Unit")[2:4] == [(w["w"], "Water pump", "PN-200", "120", "G"), (w["s"], "Seal", "PN-201", "", "G")]
    bom = table(files["bom.csv"])
    assert pick(bom, "Header Material", "Item Number", "Component", "Component Quantity", "Component Unit",
                "Item Category")[:2] == [(w["r"], "10", w["a"], "1", "pcs", "L"), (w["r"], "20", w["h"], "1", "pcs", "L")]


def test_a_decimal_comma_writes_numbers_with_a_comma_and_a_semicolon_delimiter(team, project):
    c = team["contributor"]
    w = machine(team, project)
    files = unzip(export(c, project, w["r"], decimal="comma"))
    bom = table(files["bom.csv"], delimiter=";")
    assert pick(bom, "Component", "Quantity", "Unit")[-1] == (w["t"], "0,5", "m")
    assert b"0.5" not in files["bom.csv"] and json.loads(files["manifest.json"])["decimal"] == "comma"


def test_the_manifest_hashes_match_the_files_and_a_repeat_changes_nothing(team, project):
    c = team["contributor"]
    w = machine(team, project)
    first = unzip(export(c, project, w["m"], view="manufacturing"))
    manifest = json.loads(first["manifest.json"])
    assert sorted(manifest["files"]) == ["bom.csv", "materials.csv", "routing.csv"]
    for name, info in manifest["files"].items():
        assert info["sha256"] == hashlib.sha256(first[name]).hexdigest() and info["bytes"] == len(first[name])
    second = unzip(export(c, project, w["m"], view="manufacturing"))
    assert {n: second[n] for n in manifest["files"]} == {n: first[n] for n in manifest["files"]}  # repeatable


def test_a_view_chooses_the_structure_and_the_routing_comes_with_it(team, project):
    c = team["contributor"]
    w = machine(team, project)
    files = unzip(export(c, project, w["m"], view="manufacturing"))
    assert pick(table(files["bom.csv"]), "Parent", "Component", "Quantity") == [
        (w["m"], w["w"], "2"), (w["m"], w["s"], "8")]
    routing = table(files["routing.csv"])
    assert list(routing[0]) == ["Assembly", "Operation number", "Operation", "Description", "Work center",
                                "Setup time [min]", "Run time per piece [min]", "Assembly Ariadne key"]
    # the operations of one assembly in the order of their operation number; the pump's own operation as well
    assert pick(routing, "Assembly", "Operation number", "Description", "Work center", "Setup time [min]",
                "Run time per piece [min]") == [
        (w["m"], "10", "Assemble pump", "WC-ASM", "5", "2.25"), (w["m"], "20", "Press seals", "WC-PRESS", "10", "0.5"),
        (w["w"], "10", "Test pump", "WC-TEST", "", "")]
    assert json.loads(files["manifest.json"])["counts"] == {"materials": 3, "bom_lines": 2, "routing_operations": 3}
    default = unzip(export(c, project, w["m"]))   # the default view (engineering) has no lines below the manufacturing root
    assert table(default["bom.csv"]) == [] and len(table(default["materials.csv"])) == 1
    bad = export(c, project, w["r"], view="service", expect=422)
    assert "not a structure view" in bad["error"]["message"]


def test_without_a_routing_binding_there_is_no_routing_file(team, project):
    c, m = team["contributor"], team["manager"]
    w = machine(team, project)
    cfg = m.get(f"/projects/{project}/config")["config"]
    cfg["semantics"].pop("operation_type", None)
    cfg["semantics"].pop("operation_link", None)
    m.put(f"/projects/{project}/config", {"config": cfg})
    files = unzip(export(c, project, w["m"], view="manufacturing"))
    assert "routing.csv" not in files and "binds no operations" in json.loads(files["manifest.json"])["routing"]
    assert c.get(f"/projects/{project}/connectors/erp/options")["routing"] is False


def test_the_model_refuses_a_half_bound_or_structural_routing(team, project):
    m = team["manager"]

    def put(edit):
        cfg = m.get(f"/projects/{project}/config")["config"]
        edit(cfg)
        return m.put(f"/projects/{project}/config", {"config": cfg}, expect=(200, 422))

    assert "error" in put(lambda cfg: cfg["semantics"].pop("operation_link"))
    assert "error" in put(lambda cfg: cfg["semantics"].update(operation_type="no_such_type"))
    assert "error" in put(lambda cfg: cfg["semantics"].update(operation_link="contains"))   # a structural link
    assert "error" not in put(lambda cfg: cfg["semantics"].update(operation_type="operation"))


def test_a_workbook_has_a_sheet_per_file_and_a_manifest(team, project):
    c = team["contributor"]
    w = machine(team, project)
    resp = export(c, project, w["m"], view="manufacturing", format="xlsx", decimal="comma")
    wb = load_workbook(io.BytesIO(resp.content), data_only=True)
    assert wb.sheetnames == ["materials", "bom", "routing", "manifest"]
    rows = list(wb["bom"].iter_rows(values_only=True))
    assert rows[0][0] == "Parent" and rows[1][3] == 2          # a number stays a number in a workbook
    manifest = dict(wb["manifest"].iter_rows(values_only=True))
    assert manifest["counts.materials"] == 3 and "files.bom.csv.sha256" in manifest


# --- mapping --------------------------------------------------------------------------------------------------------


def test_overrides_rename_columns_add_constants_and_omit(team, project):
    c = team["contributor"]
    w = machine(team, project)
    mapping = {"materials": [{"id": "material", "target": "MATNR"}, {"id": "supplier", "omit": True},
                             {"id": "plant", "target": "Plant", "source": "const:1000"},
                             {"id": "pn", "target": "Drawing", "source": "field.part_number"}],
               "bom": [{"id": "quantity", "target": "Qty", "source": "line.quantity"},
                       {"id": "usage", "target": "BOM usage", "source": "const:2"}]}
    files = unzip(export(c, project, w["r"], mapping=mapping))
    materials = table(files["materials.csv"])
    assert list(materials[0])[0] == "MATNR" and "Supplier" not in materials[0]
    assert pick(materials, "MATNR", "Plant", "Drawing")[2] == (w["w"], "1000", "PN-200")
    bom = table(files["bom.csv"])
    assert list(bom[0])[3] == "Qty" and {r["BOM usage"] for r in bom} == {"2"}
    manifest = json.loads(files["manifest.json"])
    assert {"id": "plant", "target": "Plant", "source": "const:1000"} in manifest["columns"]["materials"]


@pytest.mark.parametrize("mapping", [
    {"materials": [{"id": "material", "source": "item.colour"}]},                        # unknown item attribute
    {"materials": [{"id": "material", "source": "line.quantity"}]},                      # a line has no place there
    {"materials": [{"id": "x", "target": "X", "source": "field.no_such_field"}]},        # no item type has the field
    {"bom": [{"id": "x", "target": "X", "source": "line.nonsense"}]},
    {"bom": [{"id": "x", "target": "X", "source": "op.sequence"}]},                      # an operation is not in the BOM
    {"bom": [{"id": "x", "target": "X", "source": "const:" + "a" * 300}]},
    {"materials": [{"id": "x", "target": "X"}]},                                         # a new column needs a source
    {"materials": [{"id": "x", "source": "item.key"}]},                                  # ... and a target
    {"materials": [{"id": "description", "target": "Material"}]},                        # a target name twice
    {"materials": [{"id": "material", "target": ""}]},
    {"materials": [{"id": "Bad Id", "target": "X", "source": "item.key"}]},
    {"materials": [{"id": "material", "surprise": 1}]},
    {"materials": {"material": "x"}},
    {"labels": []},                                                                      # not a file of the handover
])
def test_an_invalid_mapping_is_refused_before_anything_is_read(team, project, db, mapping):
    c = team["contributor"]
    w = machine(team, project)
    before = audit_actions(db)
    res = export(c, project, w["r"], mapping=mapping, expect=422)
    assert res["error"]["details"]["reason"] == "invalid_mapping" and res["error"]["details"]["blocked_by"]
    assert audit_actions(db) == before


def test_an_unknown_preset_or_format_is_refused(team, project):
    c = team["contributor"]
    w = machine(team, project)
    export(c, project, w["r"], preset="sap_certified", expect=422)
    export(c, project, w["r"], format="pdf", expect=422)
    export(c, project, w["r"], decimal="space", expect=422)
    export(c, project, w["r"], surprise=True, expect=422)
    export(c, project, "SE-9999", expect=404)


def test_the_german_interface_gets_german_reasons(team, project):
    c = team["contributor"]
    w = machine(team, project)
    res = c.post(f"/projects/{project}/connectors/erp/export",
                 {"root": w["r"], "mapping": {"bom": [{"id": "x", "target": "X", "source": "line.nonsense"}]}},
                 expect=422, headers={"Accept-Language": "de"})
    assert res["error"]["message"] == "Die Spaltenzuordnung ist ungültig"
    assert "kein Merkmal einer Zeile" in res["error"]["details"]["blocked_by"][0]


# --- released only --------------------------------------------------------------------------------------------------


def test_unreleased_items_are_refused_and_listed(team, project, db):
    c = team["contributor"]
    w = machine(team, project, released=False)
    release(team, project, [k for n, k in w.items() if n != "t"])    # the tube stays in work
    before = audit_actions(db)
    res = export(c, project, w["r"], expect=422)
    assert res["error"]["details"]["reason"] == "unreleased_items"
    assert [i["key"] for i in res["error"]["details"]["items"]] == [w["t"]]
    assert res["error"]["details"]["blocked_by"] == [f"{w['t']} (In Work)"]
    assert audit_actions(db) == before                       # a refusal leaves no export behind
    preview = c.post(f"/projects/{project}/connectors/erp/preview", {"root": w["r"]}, expect=422)
    assert preview["error"]["details"]["reason"] == "unreleased_items"
    # configured otherwise it is flagged in the manifest, not refused
    files = unzip(export(c, project, w["r"], only_released=False))
    assert json.loads(files["manifest.json"])["unreleased"] == [
        {"key": w["t"], "state": "In Work", "type": "System Element"}]
    assert w["t"] in files["materials.csv"].decode()


def test_the_root_has_to_be_released_too(team, project):
    c = team["contributor"]
    w = machine(team, project, released=False)
    release(team, project, [k for n, k in w.items() if n != "r"])
    res = export(c, project, w["r"], expect=422)
    assert [i["key"] for i in res["error"]["details"]["items"]] == [w["r"]]


def test_formula_injection_is_escaped_in_csv_and_in_a_workbook(team, project):
    c = team["contributor"]
    r = part(c, project, "Root", level="product")
    evil = part(c, project, '=HYPERLINK("http://example.invalid","x")', "+SUM(A1)", supplier="@cmd")
    line(c, project, r, evil, 1, find_number="-1")
    release(team, project, [r, evil])
    files = unzip(export(c, project, r))
    materials = table(files["materials.csv"])
    assert materials[1]["Description"] == '\'=HYPERLINK("http://example.invalid","x")'
    assert (materials[1]["Part number"], materials[1]["Supplier"]) == ("'+SUM(A1)", "'@cmd")
    assert table(files["bom.csv"])[0]["Position"] == "'-1"
    wb = load_workbook(io.BytesIO(export(c, project, r, format="xlsx").content))
    cells = [cell for ws in wb for row in ws.iter_rows() for cell in row if isinstance(cell.value, str)]
    assert not [x for x in cells if x.value.startswith(("=", "+", "@")) or x.value == "-1"]
    assert "'=HYPERLINK" in "".join(str(x.value) for x in cells)


def test_a_structure_with_a_line_of_another_project_is_refused(team, project, admin):
    c = team["contributor"]
    admin.post("/projects", {"key": "OTH", "name": "Other", "template": "systems_engineering"})
    foreign = part(admin, "OTH", "Foreign part", "PN-F")
    r = part(c, project, "Root", level="product")
    line(admin, project, r, f"OTH:{foreign}", 1)
    release(team, project, [r])
    # the contributor cannot read the other project (a redacted line), the administrator can: refused either way
    assert export(c, project, r, expect=422)["error"]["details"]["reason"] == "foreign_lines"
    assert export(admin, project, r, expect=422)["error"]["details"]["reason"] == "foreign_lines"


# --- delta against a baseline ---------------------------------------------------------------------------------------


def make_free_to_revise(manager, project):
    cfg = manager.get(f"/projects/{project}/config")["config"]
    for t in cfg["item_types"]:
        t["change_controlled"] = False
    manager.put(f"/projects/{project}/config", {"config": cfg})


def test_a_delta_lists_added_changed_and_removed_lines_and_materials(team, project):
    c, r, m = team["contributor"], team["reviewer"], team["manager"]
    make_free_to_revise(m, project)
    w = machine(team, project)
    base = r.post(f"/projects/{project}/baselines", {"name": "Handed over 1", "scope": w["m"],
                                                     "revision_rule": "released"})
    # in the manufacturing structure: a line is added, a quantity changed, a line removed, a part revised
    new = part(c, project, "Gasket", "PN-400")
    release(team, project, [new])
    line(c, project, w["m"], new, 3, type_="assembled_from")                           # added
    seal_line = next(x for x in c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")["rows"]
                     if x["key"] == w["s"])
    c.patch(f"/projects/{project}/links/{seal_line['link_id']}", {"attributes": {"quantity": 6}})   # changed
    pump_line = next(x for x in c.get(f"/projects/{project}/items/{w['m']}/bom?view=manufacturing")["rows"]
                     if x["key"] == w["w"])
    c.delete(f"/projects/{project}/links/{pump_line['link_id']}")                      # removed
    c.post(f"/projects/{project}/items/{w['s']}/revise", {})
    c.patch(f"/projects/{project}/items/{w['s']}", {"title": "Seal, silicone"})
    release(team, project, [w["s"]])
    files = unzip(export(c, project, w["m"], view="manufacturing", since_baseline=base["name"]))
    manifest = json.loads(files["manifest.json"])
    assert manifest["baseline"] == {"id": base["id"], "name": "Handed over 1"}
    assert manifest["delta"]["lines"] == {"added": 1, "changed": 1, "removed": 1}
    assert manifest["delta"]["materials"] == {"added": 1, "changed": 1, "removed": 1}
    assert pick(table(files["bom.csv"]), "Component", "Quantity", "Change") == [
        (w["s"], "6", "changed"), (new, "3", "added"), (w["w"], "2", "removed")]
    materials = pick(table(files["materials.csv"]), "Material", "Description", "Revision", "Change")
    assert materials == [(w["s"], "Seal, silicone", "B", "changed"), (new, "Gasket", "A", "added"),
                         (w["w"], "Water pump", "A", "removed")]
    # a baseline of a structure holds no operations: the routing is complete, and the manifest says there is no delta
    assert manifest["delta"]["operations"] is None and manifest["routing"].startswith("included in full")
    assert pick(table(files["routing.csv"]), "Operation", "Change") == [(w["o2"], ""), (w["o1"], "")]
    # the id works as well as the name, and the file is the same
    again = unzip(export(c, project, w["m"], view="manufacturing", since_baseline=base["id"]))
    assert again["bom.csv"] == files["bom.csv"] and again["materials.csv"] == files["materials.csv"]


def test_a_delta_of_an_unchanged_structure_is_empty(team, project):
    c, r = team["contributor"], team["reviewer"]
    w = machine(team, project)
    r.post(f"/projects/{project}/baselines", {"name": "Frozen", "scope": w["r"], "revision_rule": "released"})
    files = unzip(export(c, project, w["r"], since_baseline="Frozen"))
    assert table(files["materials.csv"]) == [] and table(files["bom.csv"]) == []
    assert json.loads(files["manifest.json"])["counts"]["materials"] == 0


def test_a_delta_changes_operations_too(team, project):
    c, r, m = team["contributor"], team["reviewer"], team["manager"]
    make_free_to_revise(m, project)
    w = machine(team, project)
    r.post(f"/projects/{project}/baselines", {"name": "Ops", "revision_rule": "released"})   # the whole project
    new = new_item(c, project, "operation", "Pack", fields={"sequence": 30, "work_center": "WC-PACK"})["key"]
    release(team, project, [new])
    line(c, project, w["m"], new, type_="has_operation")
    c.post(f"/projects/{project}/items/{w['o1']}/revise", {})
    c.patch(f"/projects/{project}/items/{w['o1']}", {"fields": {"run_time": 0.75}})
    release(team, project, [w["o1"]])
    files = unzip(export(c, project, w["m"], view="manufacturing", since_baseline="Ops"))
    assert pick(table(files["routing.csv"]), "Operation", "Run time per piece [min]", "Change") == [
        (w["o1"], "0.75", "changed"), (new, "", "added")]
    assert json.loads(files["manifest.json"])["delta"]["operations"] == {"added": 1, "changed": 1, "removed": 0}


def test_a_baseline_that_cannot_answer_is_refused(team, project, admin):
    c, r = team["contributor"], team["reviewer"]
    w = machine(team, project)
    other = r.post(f"/projects/{project}/baselines", {"name": "Of the housing", "scope": w["a"],
                                                      "revision_rule": "released"})
    assert "another structure" in export(c, project, w["r"], since_baseline=other["name"], expect=422)["error"]["message"]
    assert "not found" in export(c, project, w["r"], since_baseline="no such baseline", expect=422)["error"]["message"]
    r.post(f"/projects/{project}/baselines", {"name": "Twin", "revision_rule": "released"})
    r.post(f"/projects/{project}/baselines", {"name": "Twin", "revision_rule": "released"})
    assert "use the id" in export(c, project, w["r"], since_baseline="Twin", expect=422)["error"]["message"]
    admin.post("/projects", {"key": "OTH", "name": "Other", "template": "systems_engineering"})
    foreign = admin.post("/projects/OTH/baselines", {"name": "Foreign", "revision_rule": "latest"})
    assert "not found" in export(c, project, w["r"], since_baseline=foreign["id"], expect=422)["error"]["message"]


# --- ERP numbers back -----------------------------------------------------------------------------------------------


def upload(api, project, text, name="numbers.csv", dry_run=None, expect=200):
    data = {} if dry_run is None else {"dry_run": "true" if dry_run else "false"}
    return api.post(f"/projects/{project}/connectors/erp/numbers", files={"file": (name, text.encode(), "text/csv")},
                    data=data, expect=expect)


def refs(db):
    db.rollback()
    return [(r.system, r.kind, r.external_id) for r in db.execute(select(ExternalRef)).scalars()]


def test_numbers_come_back_and_are_used_in_the_next_export(team, project, db):
    c = team["contributor"]
    w = machine(team, project)
    before = db.execute(select(Item.id, Item.version_no)).all()
    file = f"key,erp_number\n{w['r']},4711\n{w['w']},10000815\n{w['s']},10000816\n"
    preview = upload(c, project, file)                                  # no dry_run field: a dry run
    assert preview["dry_run"] is True and preview["applied"] is False
    assert preview["summary"] == {"rows": 3, "assigned": 3, "unchanged": 0}
    assert refs(db) == [] and "connector.erp_numbers" not in audit_actions(db)
    applied = upload(c, project, file, dry_run=False)
    assert applied["applied"] is True and applied["summary"]["assigned"] == 3
    assert sorted(refs(db)) == [("erp", "material", "10000815"), ("erp", "material", "10000816"),
                                ("erp", "material", "4711")]
    assert audit_actions(db).count("connector.erp_numbers") == 1
    db.rollback()
    assert db.execute(select(Item.id, Item.version_no)).all() == before   # no new item version: released stays released
    shown = c.get(f"/projects/{project}/items/{w['w']}/external-refs")
    assert [(r["system"], r["kind"], r["external_id"]) for r in shown] == [("erp", "material", "10000815")]
    again = upload(c, project, file, dry_run=False)                      # repeated: nothing changes
    assert again["summary"] == {"rows": 3, "assigned": 0, "unchanged": 3}
    assert audit_actions(db).count("connector.erp_numbers") == 1 and len(refs(db)) == 3
    # the next export uses the numbers, and keeps the Ariadne key beside them
    files = unzip(export(c, project, w["r"]))
    assert pick(table(files["materials.csv"]), "Material", "Ariadne key")[:4] == [
        ("4711", w["r"]), (w["a"], w["a"]), ("10000815", w["w"]), ("10000816", w["s"])]
    assert pick(table(files["bom.csv"]), "Parent", "Component", "Parent Ariadne key")[:3] == [
        ("4711", w["a"], w["r"]), ("4711", w["h"], w["r"]), (w["a"], "10000815", w["a"])]


def test_numbers_can_come_in_a_workbook_and_with_german_style_columns(team, project, db):
    c = team["contributor"]
    w = machine(team, project)
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["Ariadne key", "ERP material number"])
    wb.active.append([w["h"], "A-1001"])
    out = io.BytesIO()
    wb.save(out)
    res = c.post(f"/projects/{project}/connectors/erp/numbers", data={"dry_run": "false"},
                 files={"file": ("n.xlsx", out.getvalue(), "application/octet-stream")})
    assert res["summary"]["assigned"] == 1 and refs(db) == [("erp", "material", "A-1001")]
    upload(c, project, f"key;erp_number\r\n{w['t']};B-2\r\n", dry_run=False)        # a semicolon file (German Excel)
    assert ("erp", "material", "B-2") in refs(db)


@pytest.mark.parametrize("body, code", [
    ("key,erp_number\nSE-1,100\nSE-999,101\n", "unknown_key"),                    # unknown key
    ("key,erp_number\nSE-1,100\nSE-1,101\n", "duplicate_key"),
    ("key,erp_number\nSE-1,100\nSE-2,100\n", "duplicate_number"),
    ("key,erp_number\nSE-1,\n", "incomplete"),
    ("key,erp_number\nSE-1,=1+1\n", "invalid_number"),
    ("key,erp_number\nSE-1," + "9" * 41 + "\n", "invalid_number"),
    ("key,erp_number\nSE-1,100 200\n", "invalid_number"),
])
def test_one_bad_row_refuses_the_whole_file(team, project, db, body, code):
    c = team["contributor"]
    machine(team, project)
    for dry in (True, False):
        res = upload(c, project, body, dry_run=dry, expect=422)
        assert res["error"]["details"]["reason"] == "erp_numbers_refused"
        assert code in {r["problem"] for r in res["error"]["details"]["rows"]}
    assert refs(db) == [] and "connector.erp_numbers" not in audit_actions(db)       # not even the good row


def test_a_key_of_another_project_is_the_same_error_as_an_unknown_key(team, project, admin):
    c = team["contributor"]
    machine(team, project)
    admin.post("/projects", {"key": "OTH", "name": "Other", "template": "systems_engineering"})
    foreign = new_item(admin, "OTH", "function", "Foreign function")["key"]   # FN-1: this project has no function
    own_unknown = upload(c, project, "key,erp_number\nSE-777,100\n", dry_run=False, expect=422)
    other = upload(c, project, f"key,erp_number\n{foreign},100\n", dry_run=False, expect=422)
    assert {r["problem"] for r in other["error"]["details"]["rows"]} == {"unknown_key"}
    assert other["error"]["message"] == own_unknown["error"]["message"]
    assert [x.replace(foreign, "KEY").replace("SE-777", "KEY") for x in other["error"]["details"]["blocked_by"]] == \
        [x.replace("SE-777", "KEY") for x in own_unknown["error"]["details"]["blocked_by"]]


def test_a_number_of_another_item_and_a_second_number_for_one_item_are_refused(team, project, db):
    c = team["contributor"]
    w = machine(team, project)
    upload(c, project, f"key,erp_number\n{w['r']},4711\n", dry_run=False)
    taken = upload(c, project, f"key,erp_number\n{w['a']},4711\n", dry_run=False, expect=422)
    assert taken["error"]["details"]["rows"][0]["problem"] == "number_taken"
    assert w["r"] in taken["error"]["details"]["blocked_by"][0]
    differs = upload(c, project, f"key,erp_number\n{w['r']},4712\n", dry_run=False, expect=422)
    assert differs["error"]["details"]["rows"][0]["problem"] == "number_differs"
    assert refs(db) == [("erp", "material", "4711")]
    # two numbers on one item (added by hand) make the handover refuse rather than guess
    db.rollback()
    root = db.execute(select(Item).where(Item.key == w["r"])).scalar_one()
    db.add(ExternalRef(project_id=root.project_id, item_id=root.id, system="erp", kind="material", external_id="9999"))
    db.commit()
    res = export(c, project, w["r"], expect=422)
    assert res["error"]["details"]["reason"] == "ambiguous_erp_numbers"


@pytest.mark.parametrize("name, content", [("n.csv", ""), ("n.csv", "key\nSE-1\n"), ("n.csv", "erp_number\n1\n"),
                                           ("n.json", "{}"), ("n.xlsx", "not a workbook"), ("n.pdf", "x")])
def test_an_unreadable_numbers_file_is_refused(team, project, name, content):
    c = team["contributor"]
    machine(team, project)
    res = c.post(f"/projects/{project}/connectors/erp/numbers", files={"file": (name, content.encode(), "text/plain")},
                 expect=(400, 422))
    assert "error" in res


def test_permissions_a_reader_may_export_but_not_assign_numbers_and_a_stranger_sees_nothing(team, project, make_user):
    c, viewer = team["contributor"], team["viewer"]
    w = machine(team, project)
    assert export(viewer, project, w["r"]).status_code == 200            # like every connector export: any member
    viewer.post(f"/projects/{project}/connectors/erp/preview", {"root": w["r"]})
    upload(viewer, project, f"key,erp_number\n{w['r']},1\n", dry_run=True, expect=403)
    upload(viewer, project, f"key,erp_number\n{w['r']},1\n", dry_run=False, expect=403)
    stranger, _ = make_user()
    export(stranger, project, w["r"], expect=404)
    stranger.post(f"/projects/{project}/connectors/erp/preview", {"root": w["r"]}, expect=404)
    stranger.get(f"/projects/{project}/connectors/erp/options", expect=404)
    upload(stranger, project, f"key,erp_number\n{w['r']},1\n", dry_run=False, expect=404)
    assert upload(c, project, f"key,erp_number\n{w['r']},1\n", dry_run=False)["applied"] is True


def test_the_export_is_audited_and_the_preview_is_not(team, project, db):
    c = team["contributor"]
    w = machine(team, project)
    n = len(audit_actions(db))
    pre = c.post(f"/projects/{project}/connectors/erp/preview", {"root": w["m"], "view": "manufacturing"})
    assert pre["counts"] == {"materials": 3, "bom_lines": 2, "routing_operations": 3}
    assert pre["files"]["bom.csv"]["rows"] == 2 and pre["files"]["bom.csv"]["sample"][0][2] == w["w"]
    assert len(audit_actions(db)) == n
    export(c, project, w["m"], view="manufacturing")
    db.rollback()
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "connector.exported")
                       .order_by(AuditEntry.id.desc())).scalars().first()
    assert entry.details["counts"]["materials"] == 3 and entry.details["system"] == "erp"
    assert set(entry.details["files"]) == {"bom.csv", "materials.csv", "routing.csv"}
    assert len(audit_actions(db)) == n + 1


def test_the_options_list_presets_sources_views_and_baselines(team, project):
    c, r = team["contributor"], team["reviewer"]
    machine(team, project)
    r.post(f"/projects/{project}/baselines", {"name": "B1", "revision_rule": "released"})
    o = c.get(f"/projects/{project}/connectors/erp/options")
    assert set(o["presets"]) == {"generic", "sap_like"} and o["routing"] is True and o["preset_note"]
    assert [v["key"] for v in o["views"]] == ["engineering", "manufacturing"] and o["baselines"][0]["name"] == "B1"
    assert "field.part_number" in o["sources"]["materials"] and "op.work_center" in o["sources"]["routing"]
    assert "line.find_number" in o["sources"]["bom"] and "op.work_center" not in o["sources"]["bom"]
    assert {x["key"] for x in c.get("/connectors")} >= {"erp"}
