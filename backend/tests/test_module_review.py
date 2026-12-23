"""Fixes of the review of ``verification/`` and ``planning/``: a cross-project item is read with the metamodel of its own
project (ADR-0041 decision 5), data that a result update must not destroy, one limit for every writer of records, and
views that must agree about the same data."""

import csv
import io

import pytest
from conftest import new_item
from test_cross_project_access import bump, no_leak
from test_cross_project_access import link as xlink
from test_cross_project_access import world as two_projects  # noqa: F401 — the fixture, under its own name
from test_regression import P, case, plan_of, records, release, run_of


@pytest.fixture
def world(request):
    return request.getfixturevalue("two_projects")


def tailored(admin, project, edit):
    """``project`` with its information model changed by ``edit(config)`` (before any item exists)."""
    cfg = admin.get(f"/projects/{project}/config")["config"]
    edit(cfg)
    admin.put(f"/projects/{project}/config", {"config": cfg})


# --- Group A: the metamodel of the item's own project ---------------------------------------------------------------


def test_a_planned_item_of_another_project_is_done_by_its_own_workflow(admin):
    """The task is finished in BBB, whose workflow names the state differently: it still counts as done on AAA's plan."""
    def own_state_names(cfg):
        wf = next(w for w in cfg["workflows"] if w["key"] == "task")
        for st in wf["states"]:
            if st["key"] == "done":
                st["key"] = "finished"
        for tr in wf["transitions"]:
            tr["to"] = "finished" if tr["to"] == "done" else tr["to"]
            frm = "from" if "from" in tr else "from_"
            tr[frm] = ["finished" if s == "done" else s for s in tr[frm]]

    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    tailored(admin, "BBB", own_state_names)
    rel = release(admin, "Alpha release", "AAA")
    task = new_item(admin, "BBB", "task", "Beta work", fields={"estimate": 4})
    xlink(admin, "BBB", "planned_in", task["key"], f"AAA:{rel['key']}")
    admin.post(f"/projects/BBB/items/{task['key']}/transitions/finish", {})
    plan = admin.get(f"/projects/AAA/plans/{rel['key']}")
    assert (plan["total"], plan["done"], plan["progress"]) == (1, 1, 1.0)
    assert plan["by_category"] == {"closed": 1} and plan["status"] != "at_risk"
    (row,) = plan["items"]
    assert row["done"] is True and row["state"] == "Done" and row["state_category"] == "closed"
    assert plan["burnup"][-1]["done"] == 1  # the burn-up reads the item's states the same way


def test_an_element_is_specified_when_the_requirement_of_another_project_is_released_there(admin):
    def signed_off(cfg):
        wf = next(w for w in cfg["workflows"] if w["key"] == "requirement")
        for st in wf["states"]:
            if st["key"] == "approved":
                st["key"] = "signed_off"
        frm = "from" if "from" in wf["transitions"][0] else "from_"
        sign_off = {**wf["transitions"][0], "key": "sign_off", frm: ["draft"], "to": "signed_off"}
        sign_off.pop("approval", None)
        keep = [t for t in wf["transitions"] if t["key"] == "make_obsolete"]
        keep[0][frm] = ["signed_off"]
        wf["transitions"] = [sign_off, *keep]

    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    tailored(admin, "BBB", signed_off)
    req = new_item(admin, "BBB", "system_requirement", "Beta requirement")
    admin.post(f"/projects/BBB/items/{req['key']}/transitions/sign_off", {})
    el = new_item(admin, "AAA", "system_element", "Alpha product", fields={"level": "product"})
    xlink(admin, "AAA", "satisfies", el["key"], f"BBB:{req['key']}")
    row = next(m for m in admin.get("/projects/AAA/maturity") if m["key"] == el["key"])
    assert row["requirements"] == 1 and row["specified"] == "done"  # released by BBB's own workflow


def test_run_coverage_lists_the_requirement_of_another_project_and_counts_it_for_those_who_cannot_read_it(world, admin):
    w = world
    ta = w["ta"]  # verifies BBB's requirement (the fixture)
    bump(admin, "AAA", "test_run", 3)
    run = run_of(admin, "Alpha run", {ta["key"]: "passed"}, project="AAA")
    base = f"/projects/AAA/test-runs/{run['key']}"
    full = w["both"].get(f"{base}/summary")["coverage"]
    (row,) = full["rows"]
    assert row["key"] == w["rb"]["key"] and row["project"] == "BBB" and row["cases"] == [ta["key"]]
    assert row["run_status"] == "passed" and full["targets"] == 1 and full["hidden_targets"] == 0
    assert full["cases_without_verifies"] == 0
    # the status of the requirement itself reads the same link and the same results
    status = w["both"].get(f"/projects/BBB/items/{w['rb']['key']}/verification")
    assert status["status"] == row["overall"] == "passed" and [t["key"] for t in status["tests"]] == [ta["key"]]
    # the reader of AAA only: nothing of BBB is named, the case still has its verifies link
    seen = w["a_only"].get(f"{base}/summary")["coverage"]
    assert seen["rows"] == [] and seen["targets"] == 0 and seen["hidden_targets"] == 1
    assert seen["cases_without_verifies"] == 0
    no_leak(w["a_only"].get(f"{base}/summary"), w)
    # the exports name it as PROJ:KEY
    model = w["both"].get(f"{base}/export.json")
    assert model["requirements"][0]["requirement"] == f"BBB:{w['rb']['key']}"
    assert model["records"][0]["verifies"] == [f"BBB:{w['rb']['key']}"]
    hidden = w["a_only"].get(f"{base}/export.json")
    assert hidden["requirements"] == [] and hidden["records"][0]["verifies"] == []
    no_leak(hidden, w)


# --- Group B: data and limits ---------------------------------------------------------------------------------------


def test_step_results_on_a_version_without_steps_do_not_wipe_the_result(project, admin):
    tc = case(admin, "No steps", test_steps=[])
    run = run_of(admin, "R", {tc["key"]: "passed"})
    rec = records(admin, run)[0]
    url = f"/projects/{P}/test-runs/{run['key']}/records/{rec['id']}"
    before = records(admin, run)[0]
    after = admin.patch(url, {"step_results": [{"result": "failed", "actual": "x"}]})[0]
    assert after["result"] == "passed" and after["executed_at"] == before["executed_at"]  # the evidence stays
    assert after["executed_by"] == before["executed_by"] and after["step_results"] == []
    # asking to derive the result from steps that cannot exist is refused, not silently "not run"
    admin.patch(url, {"result": "auto", "step_results": [{"result": "failed"}]}, expect=422)
    assert records(admin, run)[0]["result"] == "passed"
    # an explicit result is still taken
    assert admin.patch(url, {"result": "failed", "step_results": [{"result": "passed"}]})[0]["result"] == "failed"


JUNIT = """<?xml version="1.0"?><testsuites><testsuite name="s">{}</testsuite></testsuites>"""


def junit(keys):
    return JUNIT.format("".join(f'<testcase classname="PX" name="{k} case"/>' for k in keys)).encode()


def test_a_ci_import_keeps_the_limit_of_a_run(project, admin, monkeypatch):
    from almlight.modules.verification import selection

    cases = [case(admin, f"case {i}") for i in range(3)]
    keys = [c["key"] for c in cases]
    monkeypatch.setattr(selection, "MAX_RECORDS", 2)
    runs_before = admin.get(f"/projects/{P}/items?type=test_run&limit=1")["total"]
    for url, data in ((f"/projects/{P}/test-runs/import-junit", {}),
                      (f"/projects/{P}/test-runs/import-ci", {"dry_run": "true"}),  # the preview refuses as well
                      (f"/projects/{P}/test-runs/import-ci", {"dry_run": "false"})):
        res = admin.post(url, files={"file": ("r.xml", io.BytesIO(junit(keys)), "text/xml")}, data=data, expect=422)
        assert "at most 2 test cases" in res["error"]["message"]
    assert admin.get(f"/projects/{P}/items?type=test_run&limit=1")["total"] == runs_before  # no run was made
    ok = admin.post(f"/projects/{P}/test-runs/import-junit",
                    files={"file": ("r.xml", io.BytesIO(junit(keys[:2])), "text/xml")})
    assert ok["matched"] == 2  # the limit itself is fine


# --- Group C: views that disagree -----------------------------------------------------------------------------------


def test_the_run_rows_of_a_plan_ignore_the_records_of_deleted_cases_like_its_case_figures(project, admin):
    rel = release(admin, "R")
    keep, gone = case(admin, "keep"), case(admin, "gone")
    run = run_of(admin, "R1", {keep["key"]: "passed", gone["key"]: "failed"}, plan=rel)
    admin.delete(f"/projects/{P}/items/{gone['key']}")
    block = plan_of(admin, rel)["verification"]
    (row,) = block["run_rows"]
    assert block["cases"]["total"] == 1 and block["cases"]["passed"] == 1 and block["cases"]["failed"] == 0
    assert (row["key"], row["total"], row["passed"], row["failed"]) == (run["key"], 1, 1, 0)  # the same records


def test_a_refused_move_does_not_leave_its_successors_rescheduled(project, admin, monkeypatch):
    from almlight.core.errors import Locked
    from almlight.modules.items import service as items_svc

    def task(title, start, due, **fields):
        return new_item(admin, P, "task", title, fields={"start_date": start, "due_date": due, **fields})["key"]

    base = f"/projects/{P}"
    a = task("A started", "2026-11-02", "2026-11-06", progress=50)  # keeps its dates, ends on Friday
    b = task("B", "2026-11-02", "2026-11-06")  # must start after A: it moves, ...
    c = task("C", "2026-11-09", "2026-11-13")  # ... and C after B moves with it
    xlink(admin, P, "depends_on", b, a)
    xlink(admin, P, "depends_on", c, b)
    preview = admin.post(f"{base}/timeline/schedule", {"mode": "push"})
    assert {m["key"] for m in preview["moves"]} == {b, c}
    real = items_svc.update_item

    def refuse_b(db, project_, user, item, change, **kw):
        if item.key == b:
            raise Locked(f"{item.key} is frozen")
        return real(db, project_, user, item, change, **kw)

    monkeypatch.setattr(items_svc, "update_item", refuse_b)
    applied = admin.post(f"{base}/timeline/schedule", {"mode": "push", "dry_run": False})
    assert applied["summary"] == {"ok": 0, "skipped": 2}
    moves = {m["key"]: m for m in applied["moves"]}
    assert moves[b]["status"] == "skipped" and moves[c]["status"] == "skipped" and b in moves[c]["message"]
    assert [m["key"] for m in applied["moves"]] == [b, c]  # predecessors first
    assert admin.get(f"{base}/items/{c}")["fields"]["start_date"] == "2026-11-09"  # C was not shifted on B's account
    assert admin.get(f"{base}/items/{b}")["fields"]["start_date"] == "2026-11-02"
    assert {x["item"] for x in applied["remaining_conflicts"]} == {b}  # and B's conflict is still reported


def test_a_named_obsolete_case_is_left_out_of_the_export_unless_asked_for(project, admin):
    live, old = case(admin, "live"), case(admin, "old")
    admin.post(f"/projects/{P}/items/{old['key']}/transitions/mark_ready", {})
    admin.post(f"/projects/{P}/items/{old['key']}/transitions/make_obsolete", {})
    url = f"/projects/{P}/test-cases/export.csv"
    keys = f"keys={live['key']}&keys={old['key']}"

    def exported(query):
        text = admin.c.get(f"/api/v1{url}?{query}").content.decode("utf-8-sig")
        return {r[0] for r in list(csv.reader(io.StringIO(text)))[1:]}

    assert exported(keys) == {live["key"]}  # the same as by document and by query
    assert exported(f"{keys}&include_obsolete=true") == {live["key"], old["key"]}
    assert exported("q=old") == set() and exported("q=old&include_obsolete=true") == {old["key"]}


def test_the_pdf_report_names_every_result_in_the_language_of_the_reader(project, admin, monkeypatch):
    import reportlab.platypus as platypus

    tc = case(admin, "Range")
    req = new_item(admin, P, "system_requirement", "Req")
    xlink(admin, P, "verifies", tc["key"], req["key"])
    run = run_of(admin, "R", {tc["key"]: "passed"})
    admin.patch(f"/projects/{P}/items/{tc['key']}", {"description": "changed after the run"})  # overall: re-test
    texts: list[str] = []

    class Spy(platypus.Paragraph):
        def __init__(self, text, *a, **k):
            texts.append(str(text))
            super().__init__(text, *a, **k)

    monkeypatch.setattr(platypus, "Paragraph", Spy)
    res = admin.c.get(f"/api/v1/projects/{P}/test-runs/{run['key']}/export.pdf", headers={"Accept-Language": "de"})
    assert res.status_code == 200
    plain = [t.replace("<b>", "").replace("</b>", "") for t in texts]
    assert any("Erneuter Test" in t for t in plain)  # the overall result of the requirement
    assert any("Bestanden" in t for t in plain)  # the result in this run
    assert not [t for t in plain if t.strip() in ("retest", "passed", "not_run", "failed")]  # no raw value
