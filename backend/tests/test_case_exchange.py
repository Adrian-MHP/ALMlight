"""Test-case exchange with steps: export and import in Excel, CSV and JSON (one row per step), the fix of the steps cell
of the generic item export, and every refusal (roles, frozen cases, wrong files, bad layouts, limits)."""

import csv
import io
import json

import pytest
from conftest import new_item
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select

from almlight.modules.audit.models import AuditEntry
from almlight.modules.items.models import Item
from almlight.modules.verification import case_exchange

STEPS_2 = [{"step": "Apply 0 bar", "expected": "Reading 0.0 bar"}, {"step": "Apply 10 bar", "expected": "Reading 10.0 bar"}]
HEADER_START = ["key", "type", "title", "state", "version", "owner", "description", "applicability", "parent"]
TAIL = ["step_no", "step_action", "step_expected"]


# --- helpers --------------------------------------------------------------------------------------------------------


@pytest.fixture
def modelled(team, project):
    """The test project with tags, key/value, number and enum fields added to the test case type."""
    m = team["manager"]
    cfg = m.get(f"/projects/{project}/config")["config"]
    fields = next(t for t in cfg["item_types"] if t["key"] == "test_case")["fields"]
    fields += [{"key": "labels", "label": "Labels", "type": "tags"},
               {"key": "settings", "label": "Settings", "type": "keyvalue"},
               {"key": "priority", "label": "Priority", "type": "enum", "options": ["low", "high"]}]
    m.put(f"/projects/{project}/config", {"config": cfg})
    return team


def mk(c, project, title, steps=None, parent=None, **extra):
    fields = {"test_steps": STEPS_2 if steps is None else steps, **extra.pop("fields", {})}
    return new_item(c, project, "test_case", title, fields=fields, parent=parent, **extra)


def raw(api, url):
    return api.c.get("/api/v1" + url)


def exp(c, project, fmt, qs=""):
    return raw(c, f"/projects/{project}/test-cases/export.{fmt}{qs}").content


def post_cases(c, project, content, name="cases.csv", dry=True, expect=200, headers=None, **data):
    return c.post(f"/projects/{project}/test-cases/import",
                  files={"file": (name, io.BytesIO(content), "application/octet-stream")},
                  data={"dry_run": "true" if dry else "false", **data}, expect=expect, headers=headers or {})


def table(content):
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


def to_csv(rows):
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def reason(res):
    return res["error"]["details"].get("reason")


def get(c, project, key):
    return c.get(f"/projects/{project}/items/{key}")


def steps_of(c, project, key):
    return get(c, project, key)["fields"].get("test_steps", [])


def parent_of(c, project, key):
    links = c.get(f"/projects/{project}/items/{key}/links")
    return next((x["other"]["key"] for x in links if x["type"] == "contains" and x["direction"] == "incoming"), None)


def errors_of(res):
    return [x for x in res["results"] if x["action"] == "error"]


def results_by_key(res):
    return {r.get("key"): r for r in res["results"]}


def counts(db):
    return (db.execute(select(func.count()).select_from(Item)).scalar_one(),
            db.execute(select(func.count()).select_from(AuditEntry)).scalar_one())


# --- layout and round trip ------------------------------------------------------------------------------------------


def test_layout_one_row_per_step_with_the_key_on_every_row(modelled, project):
    c = modelled["contributor"]
    spec = new_item(c, project, "specification", "Spec")
    a = mk(c, project, "Two steps", parent=spec["key"], fields={"labels": ["a", "b"], "estimate": 2.5,
                                                                "settings": [{"key": "OS", "value": "Win"}]})
    b = mk(c, project, "No steps", steps=[], parent=spec["key"])
    rows = table(exp(c, project, "csv"))
    header = rows[0]
    assert header[:9] == HEADER_START and header[-3:] == TAIL
    assert {"test_level", "method", "automation_id", "preconditions", "estimate", "labels", "settings",
            "priority"} <= set(header)
    assert "test_steps" not in header and "verifies" in header  # the steps are rows; links are columns
    assert len(rows) == 1 + 2 + 1  # a case without steps is one row with empty step cells
    first, follow, lone = (dict(zip(header, r, strict=True)) for r in rows[1:])
    assert (first["key"], first["title"], first["parent"], first["labels"], first["estimate"], first["settings"]) == (
        a["key"], "Two steps", spec["key"], "a, b", "2.5", "OS=Win")
    assert (first["step_no"], first["step_action"], first["step_expected"]) == ("1", "Apply 0 bar", "Reading 0.0 bar")
    assert follow["key"] == a["key"] and follow["title"] == "" and follow["type"] == "" and follow["step_no"] == "2"
    assert lone["key"] == b["key"] and lone["step_action"] == "" and lone["step_no"] == ""
    # xlsx: sheet, frozen header, bold first row per case, drop-down lists from the model
    wb = load_workbook(io.BytesIO(exp(c, project, "xlsx")))
    ws = wb["Test cases"]
    assert ws.freeze_panes == "A2" and ws["A2"].font.bold and not ws["A3"].font.bold and ws["A4"].font.bold
    lists = {dv.formula1 for dv in ws.data_validations.dataValidation}
    assert '"low,high"' in lists and '"test_case"' in lists
    # json
    data = json.loads(exp(c, project, "json"))
    assert data["format"] == "ariadne-test-cases/1" and data["project"]["key"] == project
    case = next(x for x in data["cases"] if x["key"] == a["key"])
    assert case["steps"] == STEPS_2 and case["parent"] == spec["key"] and case["state"] == "draft"
    assert case["fields"]["labels"] == ["a", "b"] and case["fields"]["estimate"] == 2.5
    assert case["fields"]["settings"] == [{"key": "OS", "value": "Win"}]


def make_world(c, project):
    spec = new_item(c, project, "specification", "Spec")
    req = new_item(c, project, "system_requirement", "Measure pressure", parent=spec["key"])
    twelve = [{"step": f"Step {i}", "expected": f"Result {i}"} for i in range(1, 13)]
    cases = [
        mk(c, project, "Zero steps", steps=[], parent=spec["key"]),
        mk(c, project, "One step", steps=STEPS_2[:1], parent=spec["key"],
           description="Checks the **range**\n\n- first\n- second\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
                       "[the spec](https://example.test/spec)",
           fields={"labels": ["x", "y"], "priority": "high", "estimate": 2.5,
                   "settings": [{"key": "OS", "value": "Linux"}, {"key": "Rig", "value": "B"}],
                   "preconditions": "Sensor connected\nPower on", "automation_id": "-sensor.range"}),
        mk(c, project, "Twelve steps", steps=twelve, parent=spec["key"]),
        mk(c, project, "Multi-line =steps", steps=[
            {"step": "=SUM(A1)\nsecond line", "expected": "+1 and\nmore"},
            {"step": "'=quoted", "expected": "@home"}], parent=spec["key"]),
    ]
    c.post(f"/projects/{project}/links", {"type": "verifies", "source": cases[1]["key"], "target": req["key"]})
    return spec, req, cases


@pytest.mark.parametrize("fmt", ["xlsx", "csv", "json"])
def test_export_then_import_changes_nothing(modelled, project, fmt, db):
    c = modelled["contributor"]
    spec, req, cases = make_world(c, project)
    before = {x["key"]: get(c, project, x["key"])["version_no"] for x in cases}
    content = exp(c, project, fmt)
    res = post_cases(c, project, content, name=f"cases.{fmt}")
    assert res["format"] == fmt and res["summary"] == {"created": 0, "updated": 0, "unchanged": 4, "error": 0,
                                                         "links": 0}, res["results"]
    assert res["cases"] == 4 and res["warnings"] == []
    stats = counts(db)
    done = post_cases(c, project, content, name=f"cases.{fmt}", dry=False)
    assert done["applied"] is True and done["summary"]["unchanged"] == 4
    assert {x["key"]: get(c, project, x["key"])["version_no"] for x in cases} == before  # no new versions
    assert counts(db) == stats  # and no audit noise
    by = results_by_key(res)
    assert by[cases[2]["key"]]["steps"] == {"from": 12, "to": 12} and by[cases[0]["key"]]["steps"] == {"from": 0, "to": 0}


# --- changing, adding, removing ------------------------------------------------------------------------------------


def test_edit_add_reorder_and_delete_all_steps_in_csv(modelled, project):
    c = modelled["contributor"]
    a = mk(c, project, "Alpha", steps=STEPS_2)
    b = mk(c, project, "Beta", steps=STEPS_2)
    d = mk(c, project, "Gamma", steps=STEPS_2)
    rows = table(exp(c, project, "csv"))
    h = rows[0]
    ix = {n: h.index(n) for n in TAIL + ["key", "title"]}
    out = [h]
    for r in rows[1:]:
        r = list(r)
        if r[ix["key"]] == a["key"] and r[ix["step_no"]] == "2":
            r[ix["step_action"]] = "Apply 12 bar"  # edit a step
        if r[ix["key"]] == b["key"]:
            r[ix["step_no"]] = {"1": "2", "2": "1"}[r[ix["step_no"]]]  # reorder by number
        if r[ix["key"]] == d["key"]:
            r[ix["step_action"]] = r[ix["step_expected"]] = r[ix["step_no"]] = ""  # delete all steps ...
        out.append(r)
    extra = [""] * len(h)
    extra[ix["key"]] = a["key"]
    extra[ix["step_no"]], extra[ix["step_action"]], extra[ix["step_expected"]] = "3", "Release", "Back to 0.0 bar"
    out.append(extra)  # a new step on a repeated key, at the very end of the file
    dry = post_cases(c, project, to_csv(out))
    by = results_by_key(dry)
    assert by[a["key"]]["action"] == "updated" and by[a["key"]]["steps"] == {"from": 2, "to": 3}
    assert by[b["key"]]["steps"] == {"from": 2, "to": 2} and by[b["key"]]["action"] == "updated"
    assert by[d["key"]]["steps"] == {"from": 2, "to": 0}  # the preview shows what disappears
    assert steps_of(c, project, a["key"]) == STEPS_2  # a dry run writes nothing
    post_cases(c, project, to_csv(out), dry=False)
    assert [s["step"] for s in steps_of(c, project, a["key"])] == ["Apply 0 bar", "Apply 12 bar", "Release"]
    assert [s["step"] for s in steps_of(c, project, b["key"])] == ["Apply 10 bar", "Apply 0 bar"]
    assert steps_of(c, project, d["key"]) == []
    assert get(c, project, a["key"])["version"] == "A.2"  # through update_item: a new version


def test_follow_on_rows_without_key_and_new_cases(modelled, project):
    c = modelled["contributor"]
    spec = new_item(c, project, "specification", "Spec")
    section = new_item(c, project, "heading", "Section", parent=spec["key"])
    existing = mk(c, project, "Existing", steps=STEPS_2[:1])
    h = ["key", "type", "title", "parent", "labels", "step_no", "step_action", "step_expected"]
    rows = [h,
            [existing["key"], "", "", "", "", "1", "New first", "ok"],
            ["", "", "", "", "", "", "Azure style follow-on", "follows"],  # no key, no title: the case above
            ["", "test_case", "Brand new", "", "a, b", "", "Press the button", "It lights up"],  # new case
            ["", "", "", "", "", "", "Release it", "It goes out"],
            ["", "test_case", "Own parent", section["key"], "", "", "x", "y"],
            ["NEW-1", "test_case", "Unknown key", "", "", "", "", ""]]  # a file key is only a name
    res = post_cases(c, project, to_csv(rows), dry=False, default_parent=spec["key"])
    assert res["applied"] is True, res["results"]
    assert res["summary"]["created"] == 3 and res["summary"]["updated"] == 1
    assert [s["step"] for s in steps_of(c, project, existing["key"])] == ["New first", "Azure style follow-on"]
    items = c.get(f"/projects/{project}/items?type=test_case&limit=50")["items"]
    new = {i["title"]: i for i in items}
    brand = get(c, project, new["Brand new"]["key"])
    assert [s["step"] for s in brand["fields"]["test_steps"]] == ["Press the button", "Release it"]
    assert brand["fields"]["labels"] == ["a", "b"]
    # new cases go below the default parent unless the row names a parent of its own; existing cases are not moved
    assert parent_of(c, project, new["Brand new"]["key"]) == spec["key"]
    assert parent_of(c, project, new["Unknown key"]["key"]) == spec["key"]
    assert parent_of(c, project, new["Own parent"]["key"]) == section["key"]
    assert new["Unknown key"]["key"] != "NEW-1"
    assert parent_of(c, project, existing["key"]) is None


def test_link_cell_adds_links_and_never_removes(modelled, project):
    c = modelled["contributor"]
    r1 = new_item(c, project, "system_requirement", "R1")
    r2 = new_item(c, project, "system_requirement", "R2")
    a = mk(c, project, "Alpha")
    c.post(f"/projects/{project}/links", {"type": "verifies", "source": a["key"], "target": r1["key"]})
    rows = table(exp(c, project, "csv"))
    h = rows[0]
    rows[1][h.index("verifies")] = f"{r1['key']}, {r2['key']}"
    res = post_cases(c, project, to_csv(rows), dry=False)
    assert res["summary"]["links"] == 1
    targets = {link["other"]["key"] for link in c.get(f"/projects/{project}/items/{a['key']}/links")
               if link["type"] == "verifies"}
    assert targets == {r1["key"], r2["key"]}
    rows[1][h.index("verifies")] = ""  # an empty cell removes nothing
    post_cases(c, project, to_csv(rows), dry=False)
    assert len([link for link in c.get(f"/projects/{project}/items/{a['key']}/links")
                if link["type"] == "verifies"]) == 2


def test_without_step_columns_the_steps_stay_and_a_warning_says_so(modelled, project):
    c = modelled["contributor"]
    a = mk(c, project, "Alpha")
    rows = [["key", "title", "labels"], [a["key"], "Alpha renamed", "z"]]
    res = post_cases(c, project, to_csv(rows), dry=False)
    assert res["warnings"] == ["steps_column_missing"] and res["summary"]["updated"] == 1
    assert steps_of(c, project, a["key"]) == STEPS_2  # untouched
    assert get(c, project, a["key"])["title"] == "Alpha renamed"
    # blank description clears (as the generic import); an omitted column keeps it
    c.patch(f"/projects/{project}/items/{a['key']}", {"description": "Some text"})
    post_cases(c, project, to_csv([["key", "title"], [a["key"], "Alpha renamed"]]), dry=False)
    assert "Some text" in get(c, project, a["key"])["description"]
    post_cases(c, project, to_csv([["key", "description"], [a["key"], ""]]), dry=False)
    assert "Some text" not in get(c, project, a["key"])["description"]


def test_json_null_clears_absent_keeps_and_empty_steps_clear(modelled, project):
    c = modelled["contributor"]
    a = mk(c, project, "Alpha", fields={"automation_id": "x.y", "preconditions": "pre", "estimate": 3})
    doc = {"format": "ariadne-test-cases/1", "cases": [
        {"key": a["key"], "fields": {"automation_id": None}, "steps": []}]}
    res = post_cases(c, project, json.dumps(doc).encode(), name="c.json", dry=False)
    assert res["format"] == "json" and res["summary"]["updated"] == 1
    fields = get(c, project, a["key"])["fields"]
    assert "automation_id" not in fields  # null clears
    assert fields["preconditions"] == "pre" and fields["estimate"] == 3  # absent keeps
    assert fields.get("test_steps", []) == []  # [] clears the steps
    keep = {"format": "ariadne-test-cases/1", "cases": [{"key": a["key"], "title": "Renamed"}]}
    post_cases(c, project, json.dumps(keep).encode(), name="c.json", dry=False)
    assert get(c, project, a["key"])["title"] == "Renamed"
    # JSON creates, too, with typed values
    new = {"format": "ariadne-test-cases/1", "cases": [{"type": "test_case", "title": "From JSON", "fields": {
        "labels": ["a"], "settings": [{"key": "OS", "value": "Win"}], "estimate": 1.5},
        "steps": [{"step": "s", "expected": "e"}, "just a step"]}]}
    res = post_cases(c, project, json.dumps(new).encode(), name="c.json", dry=False)
    made = get(c, project, res["results"][0]["key"])
    assert made["fields"]["labels"] == ["a"] and made["fields"]["estimate"] == 1.5
    assert made["fields"]["test_steps"] == [{"step": "s", "expected": "e"}, {"step": "just a step", "expected": ""}]


def test_generic_export_import_works_again_and_writes_numbered_step_lines(modelled, project):
    c = modelled["contributor"]
    a = mk(c, project, "Alpha")
    content = raw(c, f"/projects/{project}/export.csv?type=test_case").content
    rows = table(content)
    cell = rows[1][rows[0].index("test_steps")]
    assert cell == "1. Apply 0 bar → Reading 0.0 bar\n2. Apply 10 bar → Reading 10.0 bar"
    res = c.post(f"/projects/{project}/import", files={"file": ("all.csv", io.BytesIO(content), "text/csv")},
                 data={"dry_run": "false"})
    # this used to fail every test case row ("must be a list of steps"): now the cell is ignored, with a warning
    assert res["applied"] is True and res["summary"] == {"unchanged": 1} and res["warnings"] == ["steps_ignored"]
    assert steps_of(c, project, a["key"]) == STEPS_2
    xlsx = raw(c, f"/projects/{project}/export.xlsx?type=test_case").content
    again = c.post(f"/projects/{project}/import", files={"file": ("all.xlsx", io.BytesIO(xlsx), "text/plain")},
                   data={"dry_run": "true"})
    assert again["summary"] == {"unchanged": 1}


def test_generic_export_is_formula_safe_and_imports_the_text_back(modelled, project):
    c = modelled["contributor"]
    tc = mk(c, project, "=HYPERLINK(\"http://x\",\"y\")", fields={"automation_id": "'=1", "preconditions": "-3"})
    xlsx = load_workbook(io.BytesIO(raw(c, f"/projects/{project}/export.xlsx?type=test_case").content))
    rows = list(xlsx.active.values)
    h = rows[0]
    assert rows[1][h.index("title")] == "'=HYPERLINK(\"http://x\",\"y\")" and rows[1][h.index("automation_id")] == "''=1"
    assert all(cell.data_type != "f" for r in xlsx.active.iter_rows() for cell in r)
    csv_bytes = raw(c, f"/projects/{project}/export.csv?type=test_case").content
    res = c.post(f"/projects/{project}/import", files={"file": ("a.csv", io.BytesIO(csv_bytes), "text/csv")},
                 data={"dry_run": "false"})
    assert res["summary"] == {"unchanged": 1}  # the original text came back exactly
    assert get(c, project, tc["key"])["fields"]["automation_id"] == "'=1"


# --- selection of the export ----------------------------------------------------------------------------------------


def test_export_selection_document_order_filters_and_project_scope(modelled, project, admin):
    c = modelled["contributor"]
    spec = new_item(c, project, "specification", "Spec")
    sec = new_item(c, project, "heading", "Section", parent=spec["key"])
    later = mk(c, project, "Created first, listed last", parent=spec["key"])
    first = mk(c, project, "Created second, listed first", parent=sec["key"])
    # the document lists the section (and what is in it) before the case that was added to the specification
    outside = mk(c, project, "Not in the document")
    keys_in_order = [r[0] for r in table(exp(c, project, "csv", f"?document={spec['key']}"))[1:] if r[1]]
    assert keys_in_order == [first["key"], later["key"]]
    assert [r[0] for r in table(exp(c, project, "csv"))[1:] if r[1]] == [later["key"], first["key"], outside["key"]]
    one = table(exp(c, project, "csv", f"?keys={outside['key']}"))
    assert [r[0] for r in one[1:]] == [outside["key"], outside["key"]] and len(one) == 3
    assert [r[0] for r in table(exp(c, project, "csv", "?q=second"))[1:] if r[1]] == [first["key"]]
    assert exp(c, project, "csv", "?state=ready").count(b"\n") == 1  # header only: no case is ready
    # obsolete cases are left out unless asked for
    r = modelled["reviewer"]
    r.post(f"/projects/{project}/items/{outside['key']}/transitions/mark_ready", {})
    r.post(f"/projects/{project}/items/{outside['key']}/transitions/make_obsolete", {})
    assert outside["key"] not in exp(c, project, "csv").decode()
    assert outside["key"] in exp(c, project, "csv", "?include_obsolete=true").decode()
    # another project's items cannot be reached through this project
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    for i in range(11):
        new_item(admin, "PY", "test_case", f"filler {i}")
    foreign = mk(admin, "PY", "Foreign")
    assert raw(c, f"/projects/{project}/test-cases/export.csv?keys={foreign['key']}").status_code == 404
    assert raw(c, f"/projects/{project}/test-cases/export.csv?document={foreign['key']}").status_code == 404
    assert foreign["title"].encode() not in exp(c, project, "csv")
    # a requirement is no test case
    req = new_item(c, project, "system_requirement", "R")
    assert raw(c, f"/projects/{project}/test-cases/export.csv?keys={req['key']}").status_code == 422


def test_export_roles_and_limits(modelled, project, monkeypatch):
    c, v = modelled["contributor"], modelled["viewer"]
    mk(c, project, "A")
    mk(c, project, "B")
    assert raw(v, f"/projects/{project}/test-cases/export.xlsx").status_code == 200  # a viewer may export
    assert raw(v, f"/projects/{project}/test-cases/export.json").status_code == 200
    monkeypatch.setattr(case_exchange, "MAX_CASES", 1)
    res = raw(c, f"/projects/{project}/test-cases/export.csv")
    assert res.status_code == 422 and res.json()["error"]["details"]["reason"] == "too_large"
    monkeypatch.setattr(case_exchange, "MAX_STEP_ROWS", 3)
    monkeypatch.setattr(case_exchange, "MAX_CASES", 20_000)
    res = raw(c, f"/projects/{project}/test-cases/export.xlsx")
    assert res.status_code == 422 and res.json()["error"]["details"]["reason"] == "too_large"


# --- refusals --------------------------------------------------------------------------------------------------------


def test_viewer_cannot_import_and_a_dry_run_writes_nothing(modelled, project, db):
    c, v = modelled["contributor"], modelled["viewer"]
    a = mk(c, project, "Alpha")
    content = exp(c, project, "csv")
    post_cases(v, project, content, expect=403)
    post_cases(v, project, content, dry=False, expect=403)
    rows = table(content)
    rows[1][rows[0].index("title")] = "Changed"
    rows.append(["", "test_case", "Brand new", *[""] * (len(rows[0]) - 3)])
    stats = counts(db)
    res = post_cases(c, project, to_csv(rows))
    assert res["dry_run"] is True and res["applied"] is False and res["summary"]["created"] == 1
    assert counts(db) == stats and get(c, project, a["key"])["title"] == "Alpha"  # items and audit untouched


def test_frozen_case_is_a_row_error_and_nothing_else_is_applied(modelled, project):
    c, r = modelled["contributor"], modelled["reviewer"]
    free = mk(c, project, "Free")
    frozen = mk(c, project, "Frozen")
    r.post(f"/projects/{project}/items/{frozen['key']}/transitions/mark_ready", {})
    rows = table(exp(c, project, "csv"))
    h = rows[0]
    for row in rows[1:]:
        if row[0] == free["key"] and row[h.index("title")]:
            row[h.index("title")] = "Free renamed"
        if row[0] == frozen["key"] and row[h.index("title")]:
            row[h.index("title")] = "Frozen renamed"
    res = post_cases(c, project, to_csv(rows), dry=False)
    assert res["applied"] is False and res["summary"]["error"] == 1
    err = next(x for x in res["results"] if x["action"] == "error")
    assert err["code"] == "locked" and err["key"] == frozen["key"] and "frozen" in err["error"]
    assert get(c, project, free["key"])["title"] == "Free"  # all or nothing
    assert get(c, project, frozen["key"])["title"] == "Frozen"
    # a frozen case that the file does not change is no error at all
    same = post_cases(c, project, exp(c, project, "csv"))
    assert same["summary"]["error"] == 0 and same["summary"]["unchanged"] == 2
    de = post_cases(c, project, to_csv(rows), headers={"Accept-Language": "de"})
    assert "gesperrt" in next(x for x in de["results"] if x["action"] == "error")["error"] or "eingefroren" in next(
        x for x in de["results"] if x["action"] == "error")["error"]


def test_reader_errors_are_reported_per_case(modelled, project):
    c = modelled["contributor"]
    a = mk(c, project, "Alpha")
    b = mk(c, project, "Beta")
    req = new_item(c, project, "system_requirement", "A requirement")
    h = ["key", "type", "title", "step_no", "step_action", "step_expected"]
    rows = [h,
            ["", "", "", "1", "Orphan", "x"],  # orphan_step: nothing above
            [a["key"], "", "", "1", "one", ""],
            [a["key"], "", "", "1", "uno", ""],  # duplicate_step_no
            [b["key"], "", "Beta", "", "", ""],
            [b["key"], "", "Other title", "", "", ""],  # inconsistent_case_rows
            [req["key"], "", "", "", "", ""],  # not_a_test_case (existing key)
            ["", "system_requirement", "New requirement", "", "", ""]]  # not_a_test_case (new row)
    res = post_cases(c, project, to_csv(rows))
    codes = {(x["row"]): x["code"] for x in res["results"] if x["action"] == "error"}
    assert codes == {2: "orphan_step", 3: "duplicate_step_no", 5: "inconsistent_case_rows", 7: "not_a_test_case",
                     8: "not_a_test_case"}
    assert res["applied"] is False and res["summary"]["error"] == 5


def test_step_limits_are_row_errors(modelled, project):
    c = modelled["contributor"]
    a = mk(c, project, "Alpha")
    b = mk(c, project, "Beta")
    h = ["key", "step_no", "step_action", "step_expected"]
    long_step = [h, [a["key"], "1", "x" * 5001, ""]]
    res = post_cases(c, project, to_csv(long_step))
    err = res["results"][0]
    assert err["action"] == "error" and "step" in json.dumps(err["details"]).lower()
    many = [h] + [[b["key"], str(i), f"step {i}", ""] for i in range(1, 302)]
    res = post_cases(c, project, to_csv(many))
    assert res["results"][0]["action"] == "error" and res["results"][0]["code"] == "too_many_steps"
    ok = [h, [a["key"], "1", "x" * 5000, ""]] + [[b["key"], str(i), f"step {i}", ""] for i in range(1, 301)]
    assert post_cases(c, project, to_csv(ok))["summary"]["error"] == 0


def test_parents_other_projects_and_unknown_keys(modelled, project, admin):
    c = modelled["contributor"]
    req = new_item(c, project, "system_requirement", "R")
    spec = new_item(c, project, "specification", "Spec")
    h = ["key", "title", "parent"]
    wrong_type = post_cases(c, project, to_csv([h, ["", "Under a requirement", req["key"]]]))
    assert errors_of(wrong_type)[0]["code"] == "validation_failed" and "structural" in errors_of(wrong_type)[0]["error"]
    unknown = post_cases(c, project, to_csv([h, ["", "Under nothing", "SPEC-999"]]))
    assert "SPEC-999" in errors_of(unknown)[0]["error"] and wrong_type["applied"] is False
    post_cases(c, project, to_csv([["key", "title"], ["", "x"]]), default_parent="NOPE-1", expect=404)
    bad_default = post_cases(c, project, to_csv([["key", "title"], ["", "x"]]), default_parent=req["key"])
    assert errors_of(bad_default)  # a requirement cannot contain a test case
    good = post_cases(c, project, to_csv([h, ["", "Under the spec", spec["key"]]]), dry=False)
    assert good["applied"] is True
    # another project's key is only a name: it neither updates nor reaches the other project's case
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    for i in range(11):
        new_item(admin, "PY", "test_case", f"filler {i}")
    foreign = mk(admin, "PY", "Foreign")
    other_key = post_cases(c, project, to_csv([["key", "title"], [foreign["key"], "Taken over?"]]), dry=False)
    assert other_key["summary"]["created"] == 1
    assert get(admin, "PY", foreign["key"])["title"] == "Foreign"
    post_cases(c, project, to_csv([["key", "title"], ["", "x"]]), default_parent=foreign["key"], expect=404)


def test_bad_files(modelled, project):
    c = modelled["contributor"]
    a = mk(c, project, "Alpha")
    assert reason(post_cases(c, project, b"MZ", name="c.xlsx", expect=422)) == "wrong_format"
    assert reason(post_cases(c, project, b"x", name="c.pdf", expect=422)) == "wrong_format"
    assert reason(post_cases(c, project, b"PK\x03\x04junk", name="c.xlsx", expect=422)) == "unreadable_file"
    assert reason(post_cases(c, project, b"[1]", name="c.json", expect=422)) == "wrong_format"
    assert reason(post_cases(c, project, b"{x", name="c.json", expect=422)) == "unreadable_file"
    assert reason(post_cases(c, project, b'{"format": "ariadne-test-cases/1", "cases": [NaN]}', name="c.json",
                             expect=422)) == "unreadable_file"
    assert reason(post_cases(c, project, b'{"format": "ariadne-test-cases/1"}', name="c.json", expect=422)
                  ) == "missing_column"
    assert reason(post_cases(c, project, to_csv([["foo", "bar"], ["1", "2"]]), expect=422)) == "missing_column"
    assert reason(post_cases(c, project, b"", expect=422)) == "missing_column"
    assert reason(post_cases(c, project, b"key,title\n" + b"A" * (21 * 1024 * 1024), expect=422)) == "file_too_large"
    too_many = to_csv([["key", "title"]] + [["", "t"]] * 50_001)
    assert reason(post_cases(c, project, too_many, expect=422)) == "too_many_rows"
    # JSON entries that are no objects, steps that are no list: rows with errors, not a crash
    bad = {"format": "ariadne-test-cases/1", "cases": [1, {"key": a["key"], "steps": 5},
                                                        {"key": a["key"], "fields": {"labels": {"a": 1}}}]}
    res = post_cases(c, project, json.dumps(bad).encode(), name="c.json")
    assert [x["action"] for x in res["results"]] == ["error", "error", "error"]
    assert res["results"][0]["code"] == "invalid_case" and res["results"][1]["code"] == "invalid_step"
    # a workbook with no sheet named "Test cases" reads its first sheet
    wb = Workbook()
    wb.active.append(["key", "title"])
    wb.active.append([a["key"], "Renamed in Excel"])
    buf = io.BytesIO()
    wb.save(buf)
    done = post_cases(c, project, buf.getvalue(), name="c.xlsx", dry=False)
    assert done["summary"]["updated"] == 1 and get(c, project, a["key"])["title"] == "Renamed in Excel"


def test_nul_and_formula_cells_in_a_case_file(modelled, project):
    c = modelled["contributor"]
    a = mk(c, project, "Alpha")
    rows = [["key", "title", "step_no", "step_action", "step_expected"],
            [a["key"], "Alpha", "1", "'=cmd|' /C calc'!A0", "bad\x00expected"]]
    done = post_cases(c, project, to_csv(rows), dry=False)
    assert done["applied"] is True
    assert steps_of(c, project, a["key"]) == [{"step": "=cmd|' /C calc'!A0", "expected": "badexpected"}]
    # and exported again it is escaped, never a formula
    wb = load_workbook(io.BytesIO(exp(c, project, "xlsx")))
    assert all(cell.data_type != "f" for r in wb.active.iter_rows() for cell in r)
    assert any(isinstance(cell.value, str) and cell.value.startswith("'=cmd") for r in wb.active.iter_rows()
               for cell in r)
