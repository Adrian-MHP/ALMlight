"""Offline execution round trip: export a run, fill it in, import it back (preview first, then apply).

Covers the three-way compare (file / origin hashes / database), conflicts and ``overwrite``, steps, the other formats
(CSV, JSON), formula safety, the audit trail and every refusal: roles, frozen run, foreign run, wrong files, bad values,
zip / entity / sparse-sheet / oversized files.
"""

import io
import json
import time
import zipfile

from conftest import new_item
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from almlight.modules.audit.models import AuditEntry

STEPS = [{"step": "Apply 0 bar", "expected": "0.0 bar"}, {"step": "Apply 10 bar", "expected": "10.0 bar"}]
XLSX_NAME = "results.xlsx"


# --- helpers --------------------------------------------------------------------------------------------------------


def case(c, project, title, steps=None, **extra):
    return new_item(c, project, "test_case", title, fields={"test_steps": STEPS if steps is None else steps}, **extra)


def make_run(c, project, n=3, steps=None, title="Run"):
    """A run of ``n`` test cases (two steps each unless ``steps`` says otherwise)."""
    cases = [case(c, project, f"Case {i}", steps) for i in range(n)]
    run = new_item(c, project, "test_run", title)
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [x["key"] for x in cases]})
    return run, cases


def records(c, project, run):
    return {r["test_case"]: r for r in c.get(f"/projects/{project}/test-runs/{run['key']}/records")}


def patch(c, project, run, rec, body, expect=200):
    return c.patch(f"/projects/{project}/test-runs/{run['key']}/records/{rec['id']}", body, expect=expect)


def export(c, project, run, fmt="xlsx", steps=True):
    url = f"/api/v1/projects/{project}/test-runs/{run['key']}/export.{fmt}" + ("" if steps else "?steps=false")
    return c.c.get(url).content  # the raw bytes (the helper's get() parses a JSON download)


def post_results(c, project, run, content, name=XLSX_NAME, dry=True, expect=200, headers=None, **flags):
    data = {"dry_run": "true" if dry else "false"} | {k: "true" if v else "false" for k, v in flags.items()}
    return c.post(f"/projects/{project}/test-runs/{run['key']}/import-results",
                  files={"file": (name, io.BytesIO(content), "application/octet-stream")}, data=data, expect=expect,
                  headers=headers or {})


def reason(res):
    return res["error"]["details"].get("reason")


def load(content):
    return load_workbook(io.BytesIO(content))


def save(wb):
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _row_of(ws, key, column="test_case"):
    header = [c.value for c in ws[1]]
    col = header.index(column) + 1
    return next(r for r in range(2, ws.max_row + 1) if ws.cell(r, col).value == key), header


def fill(content, key, **cells):
    """Set cells of the Records row of ``key`` (column name -> value)."""
    wb = load(content)
    ws = wb["Records"]
    row, header = _row_of(ws, key)
    for name, value in cells.items():
        ws.cell(row, header.index(name) + 1).value = value
    return save(wb)


def fill_steps(content, key, step, **cells):
    wb = load(content)
    ws = wb["Steps"]
    header = [c.value for c in ws[1]]
    row = next(r for r in range(2, ws.max_row + 1)
               if ws.cell(r, 1).value == key and ws.cell(r, header.index("step") + 1).value == step)
    for name, value in cells.items():
        ws.cell(row, header.index(name) + 1).value = value
    return save(wb)


def by_key(res):
    return {r["test_case"]: r for r in res["results"]}


def audit(db, action):
    return db.execute(select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)).scalars().all()


def csv_file(*lines, encoding="utf-8"):
    return "\n".join(lines).encode(encoding)


# --- the round trip -------------------------------------------------------------------------------------------------


def test_xlsx_round_trip_preview_apply_and_audit(team, project, db):
    c, r = team["contributor"], team["reviewer"]
    run, cases = make_run(c, project)
    k1, k2, k3 = (x["key"] for x in cases)
    content = export(c, project, run)
    wb = load(content)
    assert wb[ "_ariadne"].sheet_state == "hidden"  # the origin hashes are not in the tester's way
    content = fill(content, k1, result="failed", comment="19.2 mA", duration_s=2.5)
    content = fill_steps(content, k2, 1, result="passed", actual="0.0 bar")
    content = fill_steps(content, k2, 2, result="failed", actual="9.1 bar", comment="drift")

    dry = post_results(r, project, run, content)  # the reviewer imports, it is not the tester
    assert (dry["dry_run"], dry["applied"], dry["blocked"], dry["format"]) == (True, False, False, "xlsx")
    assert dry["counts"] == {"error": 0, "conflict": 0, "update": 2, "unchanged": 1}
    assert dry["run_verified"] is True and dry["origin_checked"] is True and dry["will_apply"] == 2
    assert dry["warnings"] == [] and dry["truncated"] is False
    rows = by_key(dry)
    assert rows[k1]["changes"]["result"] == {"from": "not_run", "to": "failed"}
    assert rows[k1]["changes"]["comment"] == {"from": None, "to": "19.2 mA"}
    assert rows[k1]["changes"]["duration_s"] == {"from": None, "to": 2.5}
    assert rows[k2]["changes"]["steps"] == {"from": 0, "to": 2, "changed": 2}
    assert rows[k2]["changes"].get("result") is None  # derived from the steps when the file is applied
    assert rows[k3]["status"] == "unchanged"
    assert [x["status"] for x in dry["results"]] == ["update", "update", "unchanged"]  # unchanged rows come last
    assert all(x["result"] == "not_run" for x in records(c, project, run).values())  # a preview writes nothing
    assert audit(db, "testrun.results_imported") == []

    done = post_results(r, project, run, content, dry=False)
    assert done["applied"] is True and done["applied_count"] == 2
    recs = {x["test_case"]: x for x in done["records"]}
    assert (recs[k1]["result"], recs[k1]["comment"], recs[k1]["duration_ms"]) == ("failed", "19.2 mA", 2500)
    assert recs[k2]["result"] == "failed"  # derived from the step results, as the UI does
    assert [s["result"] for s in recs[k2]["step_results"]] == ["passed", "failed"]
    assert recs[k2]["step_results"][1]["actual"] == "9.1 bar"
    assert recs[k1]["executed_by"]["username"] == "rene" and recs[k2]["executed_by"]["username"] == "rene"
    assert recs[k3]["result"] == "not_run"

    summary = audit(db, "testrun.results_imported")
    assert len(summary) == 1
    d = summary[0].details
    assert d["importer"] == "rene" and d["file"] == XLSX_NAME and len(d["sha256"]) == 64
    assert d["counts"]["update"] == 2 and sorted(d["test_cases"]) == sorted([k1, k2]) and d["origin_checked"] is True
    per_record = [e for e in audit(db, "testrun.result") if e.actor_name == "rene"]
    assert len(per_record) == 2  # every written record has its own entry

    again = post_results(c, project, run, content)  # the same file again changes nothing
    assert again["counts"] == {"error": 0, "conflict": 0, "update": 0, "unchanged": 3}
    assert post_results(c, project, run, content, dry=False)["applied_count"] == 0
    assert len(audit(db, "testrun.results_imported")) == 1  # no entry for an import that wrote nothing


def test_json_and_csv_round_trip(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project)
    k1, k2, k3 = (x["key"] for x in cases)
    model = json.loads(export(c, project, run, "json"))
    assert set(model["records"][0]["origin"]) == {"result", "comment", "duration", "defect", "steps"}
    for rec in model["records"]:
        if rec["test_case"] == k1:
            rec["result"], rec["comment"] = "passed", "ok"
        if rec["test_case"] == k2:
            rec["steps"][0]["result"] = "passed"
            rec["steps"][1]["result"] = "passed"
    payload = json.dumps(model).encode()
    dry = post_results(c, project, run, payload, name="r.json")
    assert dry["format"] == "json" and dry["origin_checked"] is True and dry["counts"]["update"] == 2
    post_results(c, project, run, payload, name="r.json", dry=False)
    recs = records(c, project, run)
    assert recs[k1]["result"] == "passed" and recs[k2]["result"] == "passed" and recs[k3]["result"] == "not_run"
    assert post_results(c, project, run, payload, name="r.json")["counts"]["unchanged"] == 3

    # CSV: two-way (no origin, no steps)
    run2, cases2 = make_run(c, project, title="Second")
    text = export(c, project, run2, "csv").decode("utf-8-sig").splitlines()
    header = text[0].split(",")
    row = text[1].split(",")
    row[header.index("result")] = "blocked"
    row[header.index("comment")] = "no sample"
    res = post_results(c, project, run2, "\n".join([text[0], ",".join(row)] + text[2:]).encode(), name="r.csv")
    assert res["format"] == "csv" and res["origin_checked"] is False and res["run_verified"] is False
    assert set(res["warnings"]) == {"run_not_verified", "no_origin"}
    assert res["counts"]["update"] == 1
    post_results(c, project, run2, "\n".join([text[0], ",".join(row)] + text[2:]).encode(), name="r.csv", dry=False)
    assert records(c, project, run2)[cases2[0]["key"]]["result"] == "blocked"


def test_three_way_a_stale_file_never_overwrites_a_result_entered_meanwhile(team, project, db):
    c = team["contributor"]
    run, cases = make_run(c, project)
    k1, k2, k3 = (x["key"] for x in cases)
    content = export(c, project, run)
    recs = records(c, project, run)
    content = fill(content, k1, result="failed")  # the tester changed k1 offline ...
    patch(c, project, run, recs[k1], {"result": "passed", "comment": "online"})  # ... somebody did it online
    patch(c, project, run, recs[k2], {"result": "passed"})  # k2: done online, the file still says "not_run"

    dry = post_results(c, project, run, content)
    rows = by_key(dry)
    assert rows[k1]["status"] == "conflict" and rows[k1]["conflicts"] == ["result"]
    assert rows[k1]["changes"]["result"] == {"from": "passed", "to": "failed"}
    assert rows[k2]["status"] == "unchanged"  # a stale untouched "not_run" is no noise and no conflict
    assert dry["counts"]["conflict"] == 1 and dry["blocked"] is False and dry["will_apply"] == 0

    done = post_results(c, project, run, content, dry=False)
    assert done["applied"] is True and done["applied_count"] == 0
    assert records(c, project, run)[k1]["result"] == "passed"  # untouched
    assert records(c, project, run)[k2]["result"] == "passed"

    forced = post_results(c, project, run, content, dry=False, overwrite=True)
    assert forced["applied_count"] == 1 and by_key(forced)[k1]["overwritten"] is True
    assert records(c, project, run)[k1]["result"] == "failed"
    entry = audit(db, "testrun.results_imported")[0]
    assert entry.details["overwritten"][k1]["result"] == "passed" and entry.details["overwritten"][k1][
        "comment"] == "online"  # what was overwritten is in the audit entry
    assert entry.details["overwrite"] is True


def test_different_fields_changed_meanwhile_merge_without_conflict(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=1)
    k = cases[0]["key"]
    content = fill(export(c, project, run), k, comment="Measured 19.2 mA")  # offline: only the comment
    patch(c, project, run, records(c, project, run)[k], {"result": "failed", "duration_ms": 900})  # online: others
    dry = post_results(c, project, run, content)
    assert dry["counts"] == {"error": 0, "conflict": 0, "update": 1, "unchanged": 0}
    assert list(by_key(dry)[k]["changes"]) == ["comment"]  # what somebody else entered is not in the way
    post_results(c, project, run, content, dry=False)
    rec = records(c, project, run)[k]
    assert (rec["result"], rec["comment"], rec["duration_ms"]) == ("failed", "Measured 19.2 mA", 900)


def test_two_way_import_protects_evidence_too(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project)
    k1, k2, _ = (x["key"] for x in cases)
    recs = records(c, project, run)
    patch(c, project, run, recs[k1], {"result": "passed"})
    csv = csv_file("test_case;result;comment", f"{k1};failed;x", f"{k2};passed;y")
    dry = post_results(c, project, run, csv, name="r.csv")
    rows = by_key(dry)
    assert rows[k1]["status"] == "conflict" and rows[k2]["status"] == "update"  # evidence there, differing file
    post_results(c, project, run, csv, name="r.csv", dry=False)
    assert records(c, project, run)[k1]["result"] == "passed" and records(c, project, run)[k2]["result"] == "passed"


def test_a_result_entered_between_preview_and_apply_is_seen_under_the_lock(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project)
    k1 = cases[0]["key"]
    content = fill(export(c, project, run), k1, result="failed")
    assert post_results(c, project, run, content)["counts"]["update"] == 1  # the preview says: update
    patch(c, project, run, records(c, project, run)[k1], {"result": "passed"})  # ... then somebody else is faster
    done = post_results(c, project, run, content, dry=False)  # apply plans again, under the run's lock
    assert done["counts"]["conflict"] == 1 and done["applied_count"] == 0
    assert records(c, project, run)[k1]["result"] == "passed"


def test_steps_derived_result_and_contradiction_warning(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    k1, k2 = (x["key"] for x in cases)
    content = export(c, project, run)
    content = fill_steps(content, k1, 1, result="passed")
    content = fill_steps(content, k1, 2, result="passed")
    content = fill(content, k2, result="passed")  # the tester says passed ...
    content = fill_steps(content, k2, 1, result="failed", actual="no")  # ... although a step failed
    dry = post_results(c, project, run, content)
    rows = by_key(dry)
    assert rows[k2]["warnings"] == ["result_contradicts_steps"] and rows[k1]["warnings"] == []
    post_results(c, project, run, content, dry=False)
    recs = records(c, project, run)
    assert recs[k1]["result"] == "passed"  # derived
    assert recs[k2]["result"] == "passed"  # the tester's word wins, flagged in the preview


def test_changed_steps_derive_the_result_unless_it_was_set_meanwhile(team, project):
    c, r = team["contributor"], team["reviewer"]
    run, cases = make_run(c, project, n=1)
    k = cases[0]["key"]
    export1 = export(c, project, run)
    export1 = fill_steps(fill_steps(export1, k, 1, result="passed"), k, 2, result="passed")
    post_results(c, project, run, export1, dry=False)
    assert records(c, project, run)[k]["result"] == "passed"  # nobody touched the result: derived, as the UI does
    # the reviewer sets a verdict of their own after the export: it stays, and so does who gave it
    run2, cases2 = make_run(c, project, n=1, title="Second")
    k2 = cases2[0]["key"]
    export2 = export(c, project, run2)
    patch(r, project, run2, records(c, project, run2)[k2], {"result": "failed"})
    export2 = fill_steps(fill_steps(export2, k2, 1, result="passed"), k2, 2, result="passed")
    dry = post_results(c, project, run2, export2)
    assert dry["counts"]["update"] == 1 and dry["counts"]["conflict"] == 0  # the steps are a clean update
    post_results(c, project, run2, export2, dry=False)
    rec2 = records(c, project, run2)[k2]
    assert rec2["result"] == "failed" and rec2["executed_by"]["username"] == "rene"
    assert [s["result"] for s in rec2["step_results"]] == ["passed", "passed"]


def test_defect_and_other_fields_apply_and_unchanged_rows_stay_quiet(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    k1 = cases[0]["key"]
    pr = new_item(c, project, "problem_report", "Drift")
    content = fill(export(c, project, run), k1, result="failed", defect=pr["key"].lower())
    done = post_results(c, project, run, content, dry=False)
    assert done["applied_count"] == 1 and records(c, project, run)[k1]["defect"] == pr["key"]
    # a blank cell is no statement: nothing is ever cleared by a file
    cleared = fill(content, k1, result=None, comment=None, defect=None, duration_s=None)
    again = post_results(c, project, run, cleared, dry=False)
    assert again["applied_count"] == 0 and records(c, project, run)[k1]["defect"] == pr["key"]
    # "not_run" is a statement: it resets a result
    reset = fill(export(c, project, run), k1, result="not_run")
    assert post_results(c, project, run, reset, dry=False)["applied_count"] == 1
    assert records(c, project, run)[k1]["result"] == "not_run"


def test_formula_text_round_trips_exactly(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    k1, k2 = (x["key"] for x in cases)
    recs = records(c, project, run)
    patch(c, project, run, recs[k1], {"result": "passed", "comment": '=HYPERLINK("http://x","y")'})
    patch(c, project, run, recs[k2], {"result": "passed", "comment": "'=1"})
    content = export(c, project, run)
    ws = load(content)["Records"]
    comments = [r[13] for r in ws.iter_rows(min_row=2, values_only=True)]
    assert comments == ["'=HYPERLINK(\"http://x\",\"y\")", "''=1"]  # escaped, so no spreadsheet evaluates it
    assert post_results(c, project, run, content)["counts"] == {"error": 0, "conflict": 0, "update": 0, "unchanged": 2}
    # a tester's comment comes back as typed
    changed = fill(content, k1, comment="'=SUM(A1)")
    post_results(c, project, run, changed, dry=False)
    assert records(c, project, run)[k1]["comment"] == "=SUM(A1)"
    # a file with data only: a formula cell is read as its cached value, never evaluated
    wb = Workbook()
    ws2 = wb.active
    ws2.title = "Records"
    ws2.append(["test_case", "comment"])
    ws2.append([k2, "=1+1"])
    res = post_results(c, project, run, save(wb), dry=True)
    assert res["counts"]["error"] == 0 and by_key(res)[k2]["status"] == "unchanged"  # no cached value: no statement


def test_cp1252_semicolon_csv_with_decimal_comma(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    k1, k2 = (x["key"] for x in cases)
    csv = csv_file("test_case;result;comment;duration_s", f"{k1};passed;Prüfung bestanden;1,5",
                   f"{k2};failed;Spannung zu niedrig;0,25", encoding="cp1252")
    done = post_results(c, project, run, csv, name="ergebnisse.csv", dry=False)
    assert done["applied_count"] == 2
    recs = records(c, project, run)
    assert recs[k1]["comment"] == "Prüfung bestanden" and recs[k1]["duration_ms"] == 1500
    assert recs[k2]["duration_ms"] == 250


def test_nul_characters_are_removed_not_stored_or_fatal(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=1)
    k = cases[0]["key"]
    csv = csv_file("test_case,result,comment", f"{k},passed,bad\x00comment")
    post_results(c, project, run, csv, name="r.csv", dry=False)
    assert records(c, project, run)[k]["comment"] == "badcomment"


# --- refusals: who, what, when --------------------------------------------------------------------------------------


def far_run(api, project, n=8):
    """A test run of another project whose key (TR-n) no run of the test project has."""
    for i in range(n - 1):
        new_item(api, project, "test_run", f"filler {i}")
    return new_item(api, project, "test_run", "Their run")


def test_roles_foreign_runs_and_frozen_runs(team, project, admin):
    c, v = team["contributor"], team["viewer"]
    run, cases = make_run(c, project, n=1)
    content = export(c, project, run)
    post_results(v, project, run, content, expect=403)
    post_results(v, project, run, content, dry=False, expect=403)
    # a requirement is no run; another project's run is "not found" in this one
    req = new_item(c, project, "system_requirement", "R")
    post_results(c, project, req, content, expect=404)
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    other_run = far_run(admin, "PY")
    assert post_results(c, project, other_run, content, expect=404)["error"]["code"] == "not_found"
    post_results(c, "PY", other_run, content, expect=(403, 404))  # not a member of the other project
    # a completed run is frozen: refused for a preview as well
    patch(c, project, run, records(c, project, run)[cases[0]["key"]], {"result": "passed"})
    c.post(f"/projects/{project}/items/{run['key']}/transitions/start", {})
    c.post(f"/projects/{project}/items/{run['key']}/transitions/complete", {})
    for dry in (True, False):
        assert post_results(c, project, run, content, dry=dry, expect=423)["error"]["code"] == "locked"


def test_a_file_of_another_run_or_project_is_refused(team, project):
    c = team["contributor"]
    run_a, _ = make_run(c, project, n=1, title="A")
    run_b, cases_b = make_run(c, project, n=1, title="B")
    res = post_results(c, project, run_b, export(c, project, run_a), expect=422)
    assert reason(res) == "run_mismatch" and run_a["key"] in res["error"]["message"]
    assert res["error"]["details"]["expected"]["run"] == run_b["key"]
    # the hidden sheet names the project as well: a file of another project is refused
    wb = load(export(c, project, run_b))
    wb["_ariadne"]["B2"] = "PY"
    assert reason(post_results(c, project, run_b, save(wb), expect=422)) == "run_mismatch"
    j = json.loads(export(c, project, run_b, "json"))
    j["project"]["key"] = "PY"
    assert reason(post_results(c, project, run_b, json.dumps(j).encode(), name="x.json", expect=422)
                  ) == "run_mismatch"
    j["project"]["key"], j["run"]["key"] = project, run_a["key"]
    assert reason(post_results(c, project, run_b, json.dumps(j).encode(), name="x.json", expect=422)
                  ) == "run_mismatch"
    assert records(c, project, run_b)[cases_b[0]["key"]]["result"] == "not_run"  # nothing was written


def test_whole_file_errors(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=1)
    k = cases[0]["key"]
    content = export(c, project, run)
    assert reason(post_results(c, project, run, b"not json at all", name="r.json", expect=422)) == "wrong_format"
    assert reason(post_results(c, project, run, json.dumps({"format": "other/1"}).encode(), name="r.json",
                               expect=422)) == "wrong_format"
    assert reason(post_results(c, project, run, b"{broken", name="r.json", expect=422)) == "unreadable_file"
    assert reason(post_results(c, project, run, b'{"format": "ariadne-test-run/1", "records": [NaN]}', name="r.json",
                               expect=422)) == "unreadable_file"
    assert reason(post_results(c, project, run, b"PK", name="r.pdf", expect=422)) == "wrong_format"
    assert reason(post_results(c, project, run, b"MZ not a zip", name="r.xlsx", expect=422)) == "wrong_format"
    assert reason(post_results(c, project, run, b"PK\x03\x04junk", name="r.xlsx", expect=422)) == "unreadable_file"
    assert reason(post_results(c, project, run, b"result;comment\npassed;x", name="r.csv", expect=422)
                  ) == "missing_column"
    assert reason(post_results(c, project, run, csv_file("test_case;title", f"{k};x"), name="r.csv", expect=422)
                  ) == "no_importable_columns"
    assert reason(post_results(c, project, run, b"", name="r.csv", expect=422)) == "missing_column"
    wb = load(content)
    del wb["Records"]
    assert reason(post_results(c, project, run, save(wb), expect=422)) == "wrong_format"
    assert content  # a good file still works after all that
    assert post_results(c, project, run, content)["counts"]["unchanged"] == 1


def test_oversized_file_is_refused_before_parsing(team, project):
    c = team["contributor"]
    run, _ = make_run(c, project, n=1)
    big = b"test_case,result\n" + b"A" * (21 * 1024 * 1024)
    assert reason(post_results(c, project, run, big, name="r.csv", expect=422)) == "file_too_large"


def test_too_many_rows(team, project):
    c = team["contributor"]
    run, _ = make_run(c, project, n=1)
    lines = ["test_case,result"] + ["TC-1,passed"] * 5001
    assert reason(post_results(c, project, run, csv_file(*lines), name="r.csv", expect=422)) == "too_many_rows"


# --- refusals: rows -------------------------------------------------------------------------------------------------


def codes(res):
    return {r["test_case"] + f"#{r['row']}": r["code"] for r in res["results"] if r["status"] == "error"}


def test_row_errors_block_the_import_unless_skip_invalid(team, project, admin):
    c = team["contributor"]
    run, cases = make_run(c, project, n=5)
    k = [x["key"] for x in cases]
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    for i in range(11):  # keys that no object of the test project has
        case(admin, "PY", f"filler {i}")
        new_item(admin, "PY", "problem_report", f"filler {i}")
    foreign = case(admin, "PY", "Foreign")
    foreign_defect = new_item(admin, "PY", "problem_report", "Their defect")
    csv = csv_file(
        "test_case;result;duration_s;defect;comment",
        f"{k[0]};passed;;;fine",
        f"{k[1]};maybe;;;",  # invalid_result
        f"{foreign['key']};passed;;;",  # unknown_case: another project's case
        "TC-9999;passed;;;",  # unknown_case
        f"{k[2]};passed;-1;;",  # invalid_duration
        f"{k[3]};passed;1;{foreign_defect['key']};",  # unknown_defect (another project's defect)
        f"{k[4]};passed;1;{k[0]};",  # not_a_defect
        ";passed;;;",  # missing_key
    )
    res = post_results(c, project, run, csv, name="r.csv")
    got = {r["row"]: r["code"] for r in res["results"] if r["status"] == "error"}
    assert got == {3: "invalid_result", 4: "unknown_case", 5: "unknown_case", 6: "invalid_duration",
                   7: "unknown_defect", 8: "not_a_defect", 9: "missing_key"}
    assert res["blocked"] is True and res["counts"]["update"] == 1 and res["counts"]["error"] == 7
    done = post_results(c, project, run, csv, name="r.csv", dry=False)  # all or nothing
    assert done["applied"] is False and done["blocked"] is True
    assert records(c, project, run)[k[0]]["result"] == "not_run"
    partial = post_results(c, project, run, csv, name="r.csv", dry=False, skip_invalid=True)
    assert partial["applied"] is True and partial["applied_count"] == 1 and partial["blocked"] is False
    assert records(c, project, run)[k[0]]["result"] == "passed" and records(c, project, run)[k[1]]["result"] == "not_run"


def test_duration_values(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=4)
    k = [x["key"] for x in cases]
    csv = csv_file("test_case,duration_s", f"{k[0]},abc", f"{k[1]},-0.5", f"{k[2]},2147484", f"{k[3]},0")
    got = codes(post_results(c, project, run, csv, name="r.csv"))
    assert got == {f"{k[0]}#2": "invalid_duration", f"{k[1]}#3": "invalid_duration", f"{k[2]}#4": "invalid_duration"}
    ok = post_results(c, project, run, csv_file("test_case,duration_s", f"{k[3]},0"), name="r.csv", dry=False)
    assert ok["applied_count"] == 1 and records(c, project, run)[k[3]]["duration_ms"] == 0
    assert post_results(c, project, run, csv_file("test_case,duration_s", f"{k[0]},2147483.647"), name="r.csv"
                        )["counts"]["update"] == 1  # the largest value the database holds


def test_duplicate_rows_are_all_refused(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    k1, k2 = (x["key"] for x in cases)
    csv = csv_file("test_case,result", f"{k1},passed", f"{k2},passed", f"{k1.lower()},failed")
    res = post_results(c, project, run, csv, name="r.csv")
    assert codes(res) == {f"{k1}#2": "duplicate_row", f"{k1}#4": "duplicate_row"}  # no silent "first wins"
    assert res["counts"]["update"] == 1


def test_version_mismatch_when_the_case_changed_since_the_export(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    k1, k2 = (x["key"] for x in cases)
    content = export(c, project, run)
    c.patch(f"/projects/{project}/items/{k1}", {"title": "Edited after the export"})
    content = fill(fill(content, k1, result="passed"), k2, result="passed")
    res = post_results(c, project, run, content)
    assert by_key(res)[k1]["code"] == "version_mismatch" and by_key(res)[k2]["status"] == "update"
    assert "A.1" in by_key(res)[k1]["error"] and "A.2" in by_key(res)[k1]["error"]  # names both versions
    untouched = post_results(c, project, run, export(c, project, run))  # a fresh export has no mismatch
    assert untouched["counts"]["error"] == 0


def test_step_errors(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    k1, k2 = (x["key"] for x in cases)
    j = json.loads(export(c, project, run, "json"))
    for rec in j["records"]:
        if rec["test_case"] == k1:
            rec["steps"] = rec["steps"][:1]  # step_count_mismatch
            rec["steps"][0]["result"] = "passed"
        else:
            rec["steps"][0]["result"] = "sort of"  # invalid_step_result
    got = codes(post_results(c, project, run, json.dumps(j).encode(), name="r.json"))
    assert got == {f"{k1}#1": "step_count_mismatch", f"{k2}#2": "invalid_step_result"}
    # a step number that is used twice
    j = json.loads(export(c, project, run, "json"))
    j["records"][0]["steps"][1]["step"] = 1
    j["records"][0]["steps"][1]["result"] = "passed"
    j["records"][0]["steps"][0]["result"] = "passed"
    assert codes(post_results(c, project, run, json.dumps(j).encode(), name="r.json")) == {
        f"{j['records'][0]['test_case']}#1": "step_numbers"}


def test_too_long_texts_are_refused_not_cut(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=3)
    k = [x["key"] for x in cases]
    j = json.loads(export(c, project, run, "json"))
    j["records"][0]["comment"] = "x" * 5001
    j["records"][1]["steps"][0]["actual"] = "y" * 5001
    j["records"][2]["steps"][1]["comment"] = "z" * 2001
    res = post_results(c, project, run, json.dumps(j).encode(), name="r.json")
    assert codes(res) == {f"{k[0]}#1": "too_long", f"{k[1]}#2": "too_long", f"{k[2]}#3": "too_long"}
    j["records"][0]["comment"] = "x" * 5000  # exactly the limit is fine
    j["records"][1]["steps"][0]["actual"] = "y" * 5000
    j["records"][2]["steps"][1]["comment"] = "z" * 2000
    assert post_results(c, project, run, json.dumps(j).encode(), name="r.json")["counts"]["error"] == 0


def test_a_deleted_case_is_refused(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    content = fill(export(c, project, run), cases[0]["key"], result="passed")
    team["manager"].delete(f"/projects/{project}/items/{cases[0]['key']}")
    assert codes(post_results(c, project, run, content)) == {f"{cases[0]['key']}#2": "case_deleted"}


# --- hostile files --------------------------------------------------------------------------------------------------


def test_zip_bomb_and_zip_with_too_many_parts_are_refused(team, project):
    c = team["contributor"]
    run, _ = make_run(c, project, n=1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/worksheets/sheet1.xml", b"0" * (6 * 1024 * 1024))  # compresses ~1000:1
    assert reason(post_results(c, project, run, buf.getvalue(), expect=422)) == "unreadable_file"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(300):
            zf.writestr(f"xl/part{i}.xml", "<a/>")
    assert reason(post_results(c, project, run, buf.getvalue(), expect=422)) == "unreadable_file"


def test_entity_bomb_in_a_workbook_is_refused(team, project):
    c = team["contributor"]
    run, _ = make_run(c, project, n=1)
    original = export(c, project, run)
    bomb = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">'
            '<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;">]>')
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(original)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "xl/worksheets/sheet2.xml":
                data = data.replace(b"<?xml version='1.0' encoding='UTF-8'?>", b"").replace(
                    b'<?xml version="1.0" encoding="UTF-8"?>', b"")
                data = bomb.encode() + data
            dst.writestr(info, data)
    assert reason(post_results(c, project, run, out.getvalue(), expect=422)) == "unreadable_file"


def test_sparse_sheet_cannot_make_the_reader_run_for_ever(team, project):
    c = team["contributor"]
    run, cases = make_run(c, project, n=2)
    k1, k2 = (x["key"] for x in cases)
    wb = Workbook()
    ws = wb.active
    ws.title = "Records"
    ws.append(["test_case", "result"])
    ws.append([k1, "passed"])
    ws["A1048576"] = k2  # a sheet that claims a million rows
    ws["B1048576"] = "failed"
    started = time.monotonic()
    res = post_results(c, project, run, save(wb))
    assert time.monotonic() - started < 20
    assert res["rows"] == 1 and by_key(res)[k1]["status"] == "update"  # the far row is never read


# --- measured, not asserted -----------------------------------------------------------------------------------------


def test_thousand_row_import_is_measured(team, project, capsys, db):
    """Measured, not asserted (the generous bound only catches a regression): ``MEASURE_ROWS=5000`` for the maximum."""
    import os

    from almlight.modules.audit import service as audit_service

    c = team["contributor"]
    n = int(os.environ.get("MEASURE_ROWS", "1000"))
    lines = "key,type,title\n" + "\n".join(f",test_case,Case {i}" for i in range(n))
    c.post(f"/projects/{project}/import", files={"file": ("cases.csv", io.BytesIO(lines.encode()), "text/csv")},
           data={"dry_run": "false"})
    all_keys, offset = [], 0
    while page := c.get(f"/projects/{project}/items?type=test_case&limit=200&offset={offset}")["items"]:
        all_keys += [i["key"] for i in page]
        offset += 200
    assert len(all_keys) == n
    run = new_item(c, project, "test_run", "Big run")
    for i in range(0, n, 1000):
        c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": all_keys[i:i + 1000]})
    wb = load(export(c, project, run))
    ws = wb["Records"]
    header = [x.value for x in ws[1]]
    rcol, ccol = header.index("result") + 1, header.index("comment") + 1
    for r in range(2, ws.max_row + 1):
        ws.cell(r, rcol).value = "passed" if r % 7 else "failed"
        ws.cell(r, ccol).value = f"measured {r}"
    content = save(wb)
    started = time.monotonic()
    dry = post_results(c, project, run, content)
    t_dry = time.monotonic() - started
    assert dry["counts"]["update"] == n and dry["truncated"] is (n > 1000)
    started = time.monotonic()
    done = post_results(c, project, run, content, dry=False)
    t_apply = time.monotonic() - started
    assert done["applied_count"] == n
    assert len(audit(db, "testrun.result")) == n  # one entry per record ...
    assert audit_service.verify_chain(db)["ok"] is True  # ... and the hash chain is intact
    with capsys.disabled():
        print(f"\n[measured] {n}-row results import: preview {t_dry:.2f} s, apply {t_apply:.2f} s "
              f"(per-record audit entries kept)")
    assert t_apply < 120
