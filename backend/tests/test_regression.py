"""Regression across runs and releases (ADR-0042): the result history of a test case, the selection source ``run``,
assigning test cases to several runs in one action, and the verification roll-up of a plan.

Everything runs through the API of projects made from the ``systems_engineering`` template. The redaction tests use the
two-project ``world`` of ``test_cross_project_access`` (AAA, BBB; a person of AAA only, one of both, one of BBB only).
"""

import csv
import io
import json
import time
import uuid

import pytest
from conftest import new_item
from sqlalchemy import select
from test_cross_project_access import MARK, SECRET, bump, no_leak
from test_cross_project_access import link as xlink
from test_cross_project_access import world as two_projects  # noqa: F401 — the fixture, under its own name

from almlight.modules.audit.models import AuditEntry
from almlight.modules.verification.models import TestRecord as Record

P = "PX"
STEPS = [{"step": "s1", "expected": "e1"}]
RESULTS = ("passed", "failed", "blocked", "skipped", "not_run")


# --- helpers -------------------------------------------------------------------------------------------------------


@pytest.fixture
def world(request):
    """AAA and BBB, with a person of AAA only, one of both and one of BBB only (``test_cross_project_access``)."""
    return request.getfixturevalue("two_projects")



def case(c, title, project=P, **fields):
    return new_item(c, project, "test_case", title, fields={"test_steps": STEPS, **fields})


def release(c, title, project=P, fields=None):
    return new_item(c, project, "release", title, fields=fields or {})


def plan_into(c, item, plan, project=P):
    return xlink(c, project, "planned_in", item["key"], plan["key"])


def run_of(c, title, results, *, plan=None, project=P, complete=False, **fields):
    """A run with the given test cases (``{case key: result}``) executed in this order, optionally planned into
    ``plan`` and completed. Results are entered one after the other, so their times are in this order."""
    run = new_item(c, project, "test_run", title, fields=fields)
    if results:
        c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": list(results)})
        by_case = {r["test_case"]: r for r in c.get(f"/projects/{project}/test-runs/{run['key']}/records")}
        for key, result in results.items():
            if result != "not_run":
                c.patch(f"/projects/{project}/test-runs/{run['key']}/records/{by_case[key]['id']}",
                        {"result": result, "comment": f"{result} in {title}"})
    if plan is not None:
        plan_into(c, run, plan, project)
    if complete:
        c.post(f"/projects/{project}/items/{run['key']}/transitions/start", {})
        c.post(f"/projects/{project}/items/{run['key']}/transitions/complete", {})
    return run


def records(c, run, project=P):
    return c.get(f"/projects/{project}/test-runs/{run['key']}/records")


def history(c, tc, query="", project=P, expect=200):
    return c.get(f"/projects/{project}/items/{tc['key']}/test-history{query}", expect=expect)


def pick(c, run, body, dry=True, project=P, expect=(200, 201)):
    return c.post(f"/projects/{project}/test-runs/{run['key']}/selection?dry_run={'true' if dry else 'false'}", body,
                  expect=expect)


def from_runs(**run):
    return {"source": "run", "run": run}


def plan_of(c, plan, project=P):
    return c.get(f"/projects/{project}/plans/{plan['key']}")


def tree(c):
    """A release with two sprints below it: (release, sprint 1, sprint 2)."""
    rel = release(c, "Release 2.0")
    s1 = release(c, "Sprint 1", fields={"kind": "iteration"})
    s2 = release(c, "Sprint 2", fields={"kind": "iteration"})
    for sprint in (s1, s2):
        xlink(c, P, "part_of", sprint["key"], rel["key"])
    return rel, s1, s2


def assign(c, runs, selection, dry=True, project=P, expect=200, **kw):
    return c.post(f"/projects/{project}/test-runs/assign?dry_run={'true' if dry else 'false'}",
                  {"runs": [r["key"] if isinstance(r, dict) else r for r in runs], "selection": selection},
                  expect=expect, **kw)


def audit_actions(db, action):
    return [e for e in db.execute(select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id))
            .scalars()]


# --- 1. history -----------------------------------------------------------------------------------------------------


def test_history_lists_every_record_newest_first_with_a_summary(project, admin):
    tc = case(admin, "Range")
    other = case(admin, "Other")
    r1 = run_of(admin, "R1", {tc["key"]: "passed", other["key"]: "passed"}, run_kind="manual", build="FW 1")
    r2 = run_of(admin, "R2", {tc["key"]: "failed"}, run_kind="regression", environment="Lab A")
    r3 = run_of(admin, "R3", {tc["key"]: "not_run"})  # planned but not executed: part of the history
    res = history(admin, tc)
    assert res["test_case"] == {"key": tc["key"], "title": "Range", "version": tc["version"], "version_no": 1}
    assert [(i["run"]["key"], i["result"]) for i in res["items"]] == [
        (r2["key"], "failed"), (r1["key"], "passed"), (r3["key"], "not_run")]  # executed newest first, unexecuted last
    assert res["total"] == 3 and res["limit"] == 100 and res["offset"] == 0
    s = res["summary"]
    assert (s["records"], s["passed"], s["failed"], s["blocked"], s["skipped"], s["not_run"]) == (3, 1, 1, 0, 0, 1)
    assert s["last_passed_at"] and s["last_failed_at"] and s["last_failed_at"] > s["last_passed_at"]
    row = res["items"][0]
    assert row["run"] == {"key": r2["key"], "title": "R2", "state": "planned", "state_label": "Planned",
                          "run_kind": "regression", "build": None, "environment": "Lab A", "variant": None}
    assert row["planned_in"] == [] and row["comment"] == "failed in R2" and row["defect"] is None
    assert row["executed_by"]["username"] == "admin" and row["executed_at"] and row["source"] == "manual"
    assert row["pinned"] is False and row["outdated"] is False and row["tested_version_no"] == 1
    assert res["items"][2]["executed_at"] is None and res["items"][2]["executed_by"] is None


def test_history_filters_by_result_and_pages_but_the_summary_stays_put(project, admin):
    tc = case(admin, "Range")
    for i, result in enumerate(("passed", "failed", "blocked", "failed", "passed")):
        run_of(admin, f"R{i}", {tc["key"]: result})
    full = history(admin, tc)
    both = history(admin, tc, "?result=failed&result=blocked")
    assert both["total"] == 3 and {i["result"] for i in both["items"]} == {"failed", "blocked"}
    assert both["summary"] == full["summary"]  # the chips of a screen do not move while one is chosen
    assert history(admin, tc, "?result=passed")["total"] == 2
    page = history(admin, tc, "?limit=2&offset=2")
    assert page["total"] == 5 and page["limit"] == 2 and page["offset"] == 2
    assert [i["record_id"] for i in page["items"]] == [i["record_id"] for i in full["items"][2:4]]
    assert history(admin, tc, "?result=skipped")["items"] == []
    # "last failed" is the failed ones only: a later blocked record does not move it
    assert full["summary"]["blocked"] == 1 and full["summary"]["last_failed_at"] < full["items"][0]["executed_at"]


def test_history_refuses_what_is_not_a_test_case_a_foreign_item_and_bad_parameters(project, admin):
    tc = case(admin, "Range")
    req = new_item(admin, P, "system_requirement", "A requirement")
    history(admin, req, expect=422)  # an item that is no test case
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    for _ in range(6):
        case(admin, "filler", "PY")
    foreign = case(admin, "Only in PY", "PY")
    assert foreign["key"] != tc["key"]
    history(admin, foreign, expect=404)  # another project's test case, asked in this one
    foreign_rel = release(admin, "Foreign release", "PY")
    for _ in range(3):
        release(admin, "more", "PY")
    history(admin, tc, "?result=bogus", expect=422)
    history(admin, tc, "?result=passed&result=nope", expect=422)
    history(admin, tc, f"?release={foreign_rel['id']}", expect=404)  # a release of another project
    history(admin, tc, f"?release={req['key']}", expect=422)  # an item that is no release
    history(admin, tc, "?release=REL-999", expect=404)
    for bad in ("?limit=0", "?limit=501", "?offset=-1"):
        history(admin, tc, bad, expect=422)
    history(admin, tc, "?limit=500")  # the bound itself is fine


def test_history_roles_and_the_error_in_german(project, team, admin, make_user):
    tc = case(admin, "Range")
    run_of(admin, "R1", {tc["key"]: "passed"})
    assert history(team["viewer"], tc)["total"] == 1  # a viewer may read it
    stranger, _ = make_user()  # a person without a role does not even learn that the project exists
    assert history(stranger, tc, expect=404)["error"]["code"] == "not_found"
    req = new_item(admin, P, "system_requirement", "A requirement")
    err = team["viewer"].get(f"/projects/{P}/items/{req['key']}/test-history", expect=422,
                             headers={"Accept-Language": "de"})
    assert err["error"]["message"] == f"{req['key']} ist kein Testfall"


def test_history_leaves_out_deleted_runs_and_records_of_other_projects_runs(project, admin, db):
    tc = case(admin, "Range")
    keep = run_of(admin, "kept", {tc["key"]: "passed"})
    gone = run_of(admin, "deleted", {tc["key"]: "failed"})
    admin.delete(f"/projects/{P}/items/{gone['key']}")
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    foreign = run_of(admin, "foreign run", {}, project="PY")
    # a record of another project's run for this case (no writer makes one; the query must still not show it)
    from almlight.modules.items.models import Item

    db.add(Record(run_id=uuid.UUID(foreign["id"]), test_case_id=uuid.UUID(tc["id"]), test_case_version_no=1,
                  test_case_revision="A", result="failed"))
    db.commit()
    assert db.execute(select(Item.project_id).where(Item.id == uuid.UUID(foreign["id"]))).scalar_one() != \
        db.execute(select(Item.project_id).where(Item.id == uuid.UUID(tc["id"]))).scalar_one()
    res = history(admin, tc)
    assert [i["run"]["key"] for i in res["items"]] == [keep["key"]] and res["total"] == 1
    assert res["summary"]["records"] == 1 and res["summary"]["failed"] == 0


def test_history_by_release_with_and_without_sub_releases(project, admin):
    rel, s1, s2 = tree(admin)
    tc = case(admin, "Range")
    a = run_of(admin, "in sprint 1", {tc["key"]: "failed"}, plan=s1)
    b = run_of(admin, "in sprint 2", {tc["key"]: "passed"}, plan=s2)
    c_ = run_of(admin, "in the release", {tc["key"]: "passed"}, plan=rel)
    run_of(admin, "nowhere", {tc["key"]: "passed"})
    keys_of = lambda res: [i["run"]["key"] for i in res["items"]]  # noqa: E731
    deep = history(admin, tc, f"?release={rel['key']}")
    assert set(keys_of(deep)) == {a["key"], b["key"], c_["key"]} and deep["total"] == 3
    assert deep["summary"]["records"] == 3  # the summary follows the release filter
    flat = history(admin, tc, f"?release={rel['key']}&subreleases=false")
    assert keys_of(flat) == [c_["key"]] and flat["summary"]["records"] == 1
    assert keys_of(history(admin, tc, f"?release={s1['key']}")) == [a["key"]]
    assert history(admin, tc)["total"] == 4
    assert [p["key"] for p in deep["items"][-1]["planned_in"]] == [s1["key"]]
    assert deep["items"][-1]["planned_in"][0]["state_label"]


def test_history_shows_the_version_a_record_executed_and_when_it_is_outdated(project, admin):
    tc = case(admin, "Range")
    run = run_of(admin, "R1", {tc["key"]: "passed"})
    pinned = new_item(admin, P, "test_run", "pinned run")
    admin.post(f"/projects/{P}/test-runs/{pinned['key']}/selection?dry_run=false",
               {"source": "keys", "keys": [tc["key"]], "pin": True})
    assert history(admin, tc)["items"][0]["outdated"] is False
    admin.patch(f"/projects/{P}/items/{tc['key']}", {"description": "changed after the run"})
    res = history(admin, tc)
    by_run = {i["run"]["key"]: i for i in res["items"]}
    executed, frozen = by_run[run["key"]], by_run[pinned["key"]]
    assert executed["tested_version_no"] == 1 and executed["outdated"] is True and res["test_case"]["version_no"] == 2
    assert executed["tested_version_label"] == "A.1" and executed["current_version_no"] == 2
    assert frozen["pinned"] is True and frozen["outdated"] is True and frozen["tested_version_label"] == "A.1"
    follows = new_item(admin, P, "test_run", "follows the head")
    admin.post(f"/projects/{P}/test-runs/{follows['key']}/records", {"test_cases": [tc["key"]]})
    head = next(i for i in history(admin, tc)["items"] if i["run"]["key"] == follows["key"])
    assert head["outdated"] is False and head["tested_version_no"] == 2 and head["tested_version_label"] == "A.2"


def test_history_names_the_defect_of_a_record(project, admin):
    tc = case(admin, "Range")
    run = run_of(admin, "R1", {tc["key"]: "failed"})
    rec = records(admin, run)[0]
    defect = admin.post(f"/projects/{P}/test-runs/{run['key']}/records/{rec['id']}/defect", {})["defect"]
    row = history(admin, tc)["items"][0]
    assert row["defect"]["key"] == defect and row["defect"]["state_label"] == "Open"


def test_history_redacts_a_release_of_a_project_the_reader_cannot_read(world, admin):
    w = world
    bump(admin, "BBB", "release")  # keys of BBB's release differ from AAA's
    rel_b = new_item(admin, "BBB", "release", f"{SECRET} release")
    ta = w["ta"]
    run = run_of(admin, "Alpha run", {ta["key"]: "passed"}, project="AAA", plan=w["rel"])
    xlink(admin, "AAA", "planned_in", run["key"], f"BBB:{rel_b['key']}")
    seen = history(w["a_only"], ta, project="AAA")
    both = history(w["both"], ta, project="AAA")
    admin_view = history(admin, ta, project="AAA")
    assert seen["items"][0]["planned_in"][0]["key"] == w["rel"]["key"]  # the project's own plan, as before
    assert seen["items"][0]["planned_in"][1:] == [MARK]
    assert SECRET not in json.dumps(seen) and rel_b["key"] not in json.dumps(seen["items"][0]["planned_in"])
    no_leak(seen, w)
    full = both["items"][0]["planned_in"][1]
    assert full["project"] == "BBB" and full["key"] == rel_b["key"] and full["title"] == f"{SECRET} release"
    assert full["state_label"]
    assert admin_view["items"][0]["planned_in"][1] == full
    # the row, total and summary are the same for every reader
    for key in ("total", "summary", "limit", "offset", "test_case"):
        assert seen[key] == both[key] == admin_view[key]
    assert len(seen["items"]) == len(both["items"]) == 1
    # filtering by the redacted release is only possible for someone who can name it
    history(w["a_only"], ta, f"?release={rel_b['key']}", project="AAA", expect=404)
    # a person without any role in AAA does not learn that the project exists
    history(w["b_only"], ta, project="AAA", expect=404)


# --- 2. selection source "run" --------------------------------------------------------------------------------------


def world_of_runs(c):
    """tc_f failed in A and passed in the later re-test B (sprint 1 and 2 of one release); tc_g failed in A and was not
    re-run; tc_h passed in A. Returns everything the tests need."""
    rel, s1, s2 = tree(c)
    f, g, h = case(c, "re-tested"), case(c, "still failing"), case(c, "green")
    a = run_of(c, "A", {f["key"]: "failed", g["key"]: "failed", h["key"]: "passed"}, plan=s1, run_kind="regression")
    b = run_of(c, "B", {f["key"]: "passed"}, plan=s2, run_kind="regression")
    return {"rel": rel, "s1": s1, "s2": s2, "f": f, "g": g, "h": h, "a": a, "b": b}


def test_a_case_failed_and_re_tested_is_selected_only_from_the_run_where_it_failed(project, admin):
    w = world_of_runs(admin)
    target = new_item(admin, P, "test_run", "Regression")
    by_release = pick(admin, target, from_runs(release=w["rel"]["key"], results=["failed"]))
    assert {c["key"] for c in by_release["candidates"]} == {w["g"]["key"]}  # f was re-tested: the latest result passed
    assert by_release["source"] == "run" and by_release["record_source"] == "run"
    by_run = pick(admin, target, from_runs(runs=[w["a"]["key"]], results=["failed"]))
    assert {c["key"] for c in by_run["candidates"]} == {w["f"]["key"], w["g"]["key"]}  # judged by run A alone
    only_b = pick(admin, target, from_runs(runs=[w["a"]["key"], w["b"]["key"]], results=["passed"]))
    assert {c["key"] for c in only_b["candidates"]} == {w["f"]["key"], w["h"]["key"]}
    assert by_release["from_runs"] == [{"key": w["a"]["key"], "title": "A"}, {"key": w["b"]["key"], "title": "B"}]
    assert by_release["release"]["key"] == w["rel"]["key"] and by_release["results"] == ["failed"]


def test_the_release_scope_follows_the_sub_releases_unless_told_not_to(project, admin):
    w = world_of_runs(admin)
    target = new_item(admin, P, "test_run", "Regression")
    deep = pick(admin, target, from_runs(release=w["rel"]["key"]))
    assert {c["key"] for c in deep["candidates"]} == {w["f"]["key"], w["g"]["key"], w["h"]["key"]}
    flat = pick(admin, target, from_runs(release=w["rel"]["key"], subreleases=False))
    assert flat["candidates"] == [] and flat["from_runs"] == []  # nothing is planned into the release itself
    s2 = pick(admin, target, from_runs(release=w["s2"]["key"]))
    assert [c["key"] for c in s2["candidates"]] == [w["f"]["key"]]  # only run B is in sprint 2


def test_an_empty_result_filter_takes_every_case_and_each_candidate_names_its_origin(project, admin):
    w = world_of_runs(admin)
    target = new_item(admin, P, "test_run", "Regression")
    res = pick(admin, target, from_runs(runs=[w["a"]["key"], w["b"]["key"]], results=[]))
    assert {c["key"] for c in res["candidates"]} == {w["f"]["key"], w["g"]["key"], w["h"]["key"]}
    origin = {c["key"]: c["origin"] for c in res["candidates"]}
    assert origin[w["f"]["key"]]["run"] == w["b"]["key"] and origin[w["f"]["key"]]["result"] == "passed"
    assert origin[w["g"]["key"]] == {"run": w["a"]["key"], "result": "failed", "version_no": 1,
                                     "executed_at": origin[w["g"]["key"]]["executed_at"]}
    assert origin[w["g"]["key"]]["executed_at"]
    assert all(c["status"] == "new" for c in res["candidates"]) and res["counts"]["new"] == 3
    # a not-run record decides only where the case has no executed record in those runs
    tc = case(admin, "never executed")
    idle = run_of(admin, "idle", {tc["key"]: "not_run"})
    res = pick(admin, target, from_runs(runs=[idle["key"]], results=["not_run"]))
    assert res["candidates"][0]["origin"]["result"] == "not_run" and res["candidates"][0]["origin"]["executed_at"] is None
    assert pick(admin, target, from_runs(runs=[idle["key"]], results=["failed"]))["candidates"] == []


def test_a_run_selection_writes_the_head_unpinned_with_the_deciding_run_as_provenance(project, admin):
    w = world_of_runs(admin)
    admin.patch(f"/projects/{P}/items/{w['g']['key']}", {"description": "revised after run A"})  # head is now version 2
    target = new_item(admin, P, "test_run", "Regression")
    done = pick(admin, target, from_runs(runs=[w["a"]["key"]], results=["failed"]), dry=False)
    assert done["added"] == 2 and done["counts"]["new"] == 2
    recs = {r["test_case"]: r for r in done["records"]}
    assert set(recs) == {w["f"]["key"], w["g"]["key"]}
    g = recs[w["g"]["key"]]
    assert g["source"] == "run" and g["pinned"] is False and g["baseline"] is None and g["result"] == "not_run"
    assert g["tested_version_no"] == 2 and g["follows_current"] is True and g["outdated"] is False  # the head, not v1
    assert g["origin"] == {"key": w["a"]["key"], "title": "A"} and g["document"] is None  # never the "document"
    assert all(r["document"] is None for r in done["records"])
    # the audit entry says where the cases came from
    again = pick(admin, target, from_runs(runs=[w["a"]["key"]], results=["failed"]))
    assert again["counts"]["already_in_run"] == 2 and again["counts"]["new"] == 0
    refreshed = pick(admin, target, from_runs(runs=[w["a"]["key"]], results=["failed"]), dry=False)
    assert refreshed["added"] == 0


def test_pin_freezes_the_head_not_the_version_of_the_earlier_record(project, admin):
    w = world_of_runs(admin)
    admin.patch(f"/projects/{P}/items/{w['g']['key']}", {"description": "revised"})
    target = new_item(admin, P, "test_run", "Frozen regression")
    done = pick(admin, target, {**from_runs(runs=[w["a"]["key"]], results=["failed"]), "pin": True}, dry=False)
    g = next(r for r in done["records"] if r["test_case"] == w["g"]["key"])
    assert g["pinned"] is True and g["tested_version_no"] == 2 and g["source"] == "run" and g["baseline"] is None


def test_a_run_selection_skips_obsolete_and_deleted_cases_and_takes_obsolete_ones_on_request(project, admin):
    w = world_of_runs(admin)
    admin.post(f"/projects/{P}/items/{w['g']['key']}/transitions/mark_ready", {})
    admin.post(f"/projects/{P}/items/{w['g']['key']}/transitions/make_obsolete", {})
    admin.delete(f"/projects/{P}/items/{w['h']['key']}")
    target = new_item(admin, P, "test_run", "Regression")
    body = from_runs(runs=[w["a"]["key"]])
    res = pick(admin, target, body)
    status = {c["key"]: c["status"] for c in res["candidates"]}
    assert status == {w["f"]["key"]: "new", w["g"]["key"]: "obsolete_skipped", w["h"]["key"]: "deleted_skipped"}
    with_obsolete = pick(admin, target, {**body, "include_obsolete": True})
    assert {c["key"]: c["status"] for c in with_obsolete["candidates"]}[w["g"]["key"]] == "new"
    done = pick(admin, target, body, dry=False)
    assert done["added"] == 1 and [r["test_case"] for r in done["records"]] == [w["f"]["key"]]


def test_the_run_being_filled_is_never_its_own_source(project, admin):
    w = world_of_runs(admin)
    refused = pick(admin, w["a"], from_runs(runs=[w["a"]["key"]]), expect=422)
    assert "itself" in refused["error"]["message"]
    other = pick(admin, w["a"], from_runs(runs=[w["b"]["key"], w["a"]["key"]]), expect=422)  # one bad name fails it
    assert "itself" in other["error"]["message"]
    # by release the run is silently left out: a regression run planned into the release it samples from
    res = pick(admin, w["b"], from_runs(release=w["rel"]["key"]))
    assert res["from_runs"] == [{"key": w["a"]["key"], "title": "A"}]  # B itself is not read
    assert {c["key"]: c["status"] for c in res["candidates"]} == {
        w["f"]["key"]: "already_in_run", w["g"]["key"]: "new", w["h"]["key"]: "new"}  # f failed in A, passed in B
    assert {c["key"]: c["origin"]["result"] for c in res["candidates"]}[w["f"]["key"]] == "failed"


def test_a_deleted_run_is_no_source(project, admin):
    w = world_of_runs(admin)
    admin.delete(f"/projects/{P}/items/{w['b']['key']}")
    target = new_item(admin, P, "test_run", "Regression")
    pick(admin, target, from_runs(runs=[w["b"]["key"]]), expect=404)
    res = pick(admin, target, from_runs(release=w["rel"]["key"]))
    assert res["from_runs"] == [{"key": w["a"]["key"], "title": "A"}]
    # the re-test is gone with its run: f failed, and it is the latest result again
    assert {c["key"] for c in pick(admin, target, from_runs(release=w["rel"]["key"], results=["failed"]))["candidates"]
            } == {w["f"]["key"], w["g"]["key"]}


def test_a_run_selection_refuses_a_bad_shape(project, admin):
    w = world_of_runs(admin)
    target = new_item(admin, P, "test_run", "Regression")
    a, rel = w["a"]["key"], w["rel"]["key"]
    refused = lambda body: pick(admin, target, body, expect=422)["error"]["message"]  # noqa: E731
    assert "needs" in refused({"source": "run"})
    assert "only for the source 'run'" in refused({"source": "keys", "keys": [w["f"]["key"]], "run": {"runs": [a]}})
    assert "only for the source 'run'" in refused({"source": "query", "run": {"results": ["failed"]}})
    assert "only for the source 'run'" in refused({"source": "document", "document": "X-1", "run": {"runs": [a]}})
    assert "exactly one" in refused(from_runs(runs=[a], release=rel))
    assert "exactly one" in refused(from_runs())
    assert "exactly one" in refused(from_runs(runs=[" "]))
    pick(admin, target, from_runs(runs=[a], results=["done"]), expect=422)  # a typo is not "nothing matches"
    pick(admin, target, from_runs(runs=[a], results=["failed"] * 6), expect=422)
    pick(admin, target, from_runs(runs=[f"TR-{i}" for i in range(51)]), expect=422)
    pick(admin, target, {"source": "run", "run": {"runs": [a], "variant": "X"}}, expect=422)  # no unknown fields
    assert pick(admin, target, from_runs(runs=[a]))["candidates"]  # and the shape itself is fine


def test_a_run_selection_cannot_reach_another_project(project, admin):
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    for _ in range(7):
        new_item(admin, "PY", "test_run", "filler")
    foreign_case = case(admin, "foreign", "PY")
    foreign_run = run_of(admin, "foreign run", {foreign_case["key"]: "failed"}, project="PY")
    foreign_rel = release(admin, "foreign release", "PY")
    plan_into(admin, foreign_run, foreign_rel, "PY")
    w = world_of_runs(admin)
    target = new_item(admin, P, "test_run", "Regression")
    assert foreign_run["key"] not in {r["key"] for r in admin.get(f"/projects/{P}/items?type=test_run")["items"]}
    pick(admin, target, from_runs(runs=[foreign_run["key"]]), expect=404)
    pick(admin, target, from_runs(runs=[foreign_run["id"]]), expect=404)  # not by id either
    pick(admin, target, from_runs(release=foreign_rel["id"]), expect=404)
    pick(admin, target, from_runs(release="REL-999"), expect=404)
    pick(admin, target, from_runs(runs=[w["f"]["key"]]), expect=404)  # an item that is no run
    refused = pick(admin, target, from_runs(release=w["a"]["key"]), expect=422)  # a run is no release
    assert "is not a release" in refused["error"]["message"]
    # a run of PY planned into a release of PX (by the cross-project link) is not a source either
    cross = release(admin, "PX release")
    xlink(admin, "PY", "planned_in", foreign_run["key"], f"PX:{cross['key']}")
    assert pick(admin, target, from_runs(release=cross["key"], results=["failed"]))["candidates"] == []


def test_a_run_selection_is_for_contributors_and_dry_runs_write_nothing(project, team, admin, db):
    w = world_of_runs(admin)
    target = new_item(admin, P, "test_run", "Regression")
    pick(team["viewer"], target, from_runs(runs=[w["a"]["key"]]), expect=403)
    before = db.execute(select(Record)).scalars().all()
    pick(team["contributor"], target, from_runs(runs=[w["a"]["key"]], results=["failed"]))
    assert len(db.execute(select(Record)).scalars().all()) == len(before)  # a dry run adds nothing
    assert [e for e in audit_actions(db, "testrun.cases_added") if e.entity_id == target["id"]] == []
    pick(team["contributor"], target, from_runs(runs=[w["a"]["key"]], results=["failed"]), dry=False)
    (entry,) = [e for e in audit_actions(db, "testrun.cases_added") if e.entity_id == target["id"]]
    assert entry.details["source"] == "run" and entry.details["runs"] == [w["a"]["key"]]
    assert entry.details["results"] == ["failed"] and sorted(entry.details["added"]) == sorted(
        [w["f"]["key"], w["g"]["key"]])
    release_pick = pick(team["contributor"], new_item(admin, P, "test_run", "From release"),
                        from_runs(release=w["rel"]["key"]), dry=False)
    assert release_pick["added"] == 3
    entry = audit_actions(db, "testrun.cases_added")[-1]
    assert entry.details["release"] == w["rel"]["key"] and entry.details["subreleases"] is True


def test_a_record_may_come_from_a_run_but_not_from_an_unknown_source(project, admin, db):
    from almlight.modules.items.models import Item
    from almlight.modules.verification import service

    tc = case(admin, "Range")
    run = new_item(admin, P, "test_run", "R")
    run_item = db.execute(select(Item).where(Item.id == uuid.UUID(run["id"]))).scalar_one()
    case_item = db.execute(select(Item).where(Item.id == uuid.UUID(tc["id"]))).scalar_one()
    assert service.new_record(run_item, case_item, source="run", source_item_id=run_item.id).source == "run"
    with pytest.raises(ValueError, match="unknown record source"):
        service.new_record(run_item, case_item, source="bogus")


def test_a_run_record_has_no_specification_in_the_exports_and_the_summary(project, admin):
    from openpyxl import load_workbook

    w = world_of_runs(admin)
    target = new_item(admin, P, "test_run", "Regression")
    pick(admin, target, from_runs(runs=[w["a"]["key"]], results=["failed"]), dry=False)
    spec = new_item(admin, P, "specification", "Spec")
    spec_run = new_item(admin, P, "test_run", "From the spec")
    xlink(admin, P, "contains", spec["key"], w["h"]["key"])
    admin.post(f"/projects/{P}/test-runs/{spec_run['key']}/selection?dry_run=false",
               {"source": "document", "document": spec["key"]})
    base = f"/projects/{P}/test-runs"
    model = admin.get(f"{base}/{target['key']}/export.json")
    assert model["records"] and all(r["source"] == "run" and r["specification"] is None for r in model["records"])
    assert w["a"]["key"] not in json.dumps([r["specification"] for r in model["records"]])  # no run under "Specification"
    csv_text = admin.c.get(f"/api/v1{base}/{target['key']}/export.csv").content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert rows and all(r["source"] == "run" and r["specification"] == "" for r in rows)
    # a document record still names its specification, in the same column
    doc_model = admin.get(f"{base}/{spec_run['key']}/export.json")
    assert doc_model["records"] and all(r["specification"] == spec["key"] for r in doc_model["records"])
    summary = admin.get(f"{base}/{target['key']}/summary")
    (src,) = summary["sources"]
    assert src["source"] == "run" and src["document"] is None and src["origin"] == {"key": w["a"]["key"], "title": "A"}
    assert src["count"] == 2
    doc_summary = admin.get(f"{base}/{spec_run['key']}/summary")["sources"][0]
    assert doc_summary["document"]["key"] == spec["key"] and doc_summary["origin"] is None
    wb = load_workbook(io.BytesIO(admin.c.get(f"/api/v1{base}/{target['key']}/export.xlsx").content))
    text = " ".join(str(c.value) for sheet in wb for row in sheet.iter_rows() for c in row if c.value is not None)
    assert f"run {w['a']['key']} (2)" in text  # the selection line names the run, not a specification
    # the other exchange formats take such a run as any other: the report renders, the filled-in file imports back
    assert admin.c.get(f"/api/v1{base}/{target['key']}/export.pdf").status_code == 200
    xlsx = admin.c.get(f"/api/v1{base}/{target['key']}/export.xlsx").content
    back = admin.post(f"{base}/{target['key']}/import-results", expect=200, data={"dry_run": "true"},
                      files={"file": ("run.xlsx", io.BytesIO(xlsx), "application/octet-stream")})
    assert back["applied"] is False and back["run_verified"] is True and back["counts"].get("error", 0) == 0
    assert back["rows"] == 2 and back["will_apply"] == 0  # nothing was filled in: nothing to do


def test_a_run_selection_changes_no_verification_status_until_a_result_is_entered(project, admin):
    w = world_of_runs(admin)
    req = new_item(admin, P, "system_requirement", "Verified requirement")
    xlink(admin, P, "verifies", w["g"]["key"], req["key"])
    before = admin.get(f"/projects/{P}/items/{req['key']}/verification")
    assert before["status"] == "failed"
    target = new_item(admin, P, "test_run", "Regression")
    pick(admin, target, from_runs(runs=[w["a"]["key"]], results=["failed"]), dry=False)
    assert admin.get(f"/projects/{P}/items/{req['key']}/verification") == before  # not-run records count for nothing
    assert admin.get(f"/projects/{P}/test-runs/{target['key']}/export-junit").status_code == 200


# --- 3. assign ------------------------------------------------------------------------------------------------------


def n_records(db):
    return len(db.execute(select(Record)).scalars().all())


def test_assign_adds_the_cases_to_every_run_and_reports_per_run(project, admin, db):
    a, b = case(admin, "A"), case(admin, "B")
    r1, r2 = new_item(admin, P, "test_run", "R1"), new_item(admin, P, "test_run", "R2")
    sel = {"source": "keys", "keys": [a["key"], b["key"]]}
    preview = assign(admin, [r1, r2], sel)  # dry run is the default
    assert preview["dry_run"] is True and preview["ok"] is True and preview["source"] == "keys"
    assert preview["summary"] == {"runs": 2, "changed": 2, "nothing_to_add": 0, "refused": 0, "added": 4}
    assert n_records(db) == 0 and audit_actions(db, "testrun.cases_assigned") == []  # nothing was written
    done = assign(admin, [r1, r2], sel, dry=False)
    assert done["dry_run"] is False and done["summary"]["added"] == 4 and done["ok"] is True
    assert [r["key"] for r in done["runs"]] == [r1["key"], r2["key"]]  # in the order of the request
    row = done["runs"][0]
    assert row["status"] == "added" and row["added"] == 2 and row["error"] is None and row["state"] == "planned"
    assert row["counts"]["new"] == 2 and row["title"] == "R1" and row["state_label"] == "Planned"
    assert n_records(db) == 4 and len(records(admin, r2)) == 2
    (summary_entry,) = audit_actions(db, "testrun.cases_assigned")  # one line for the whole action
    assert summary_entry.summary == "Assigned test cases to 2 run(s)" and summary_entry.entity_type == "project"
    assert summary_entry.details["refused"] == 0 and summary_entry.details["source"] == "keys"
    assert {r["key"] for r in summary_entry.details["runs"]} == {r1["key"], r2["key"]}
    assert len(audit_actions(db, "testrun.cases_added")) == 2  # and each run's own entry


def test_assign_again_has_nothing_to_add_and_writes_no_entry(project, admin, db):
    a = case(admin, "A")
    r1, r2 = new_item(admin, P, "test_run", "R1"), new_item(admin, P, "test_run", "R2")
    sel = {"source": "keys", "keys": [a["key"]]}
    assign(admin, [r1, r2], sel, dry=False)
    entries = len(audit_actions(db, "testrun.cases_assigned")), len(audit_actions(db, "testrun.cases_added"))
    again = assign(admin, [r1, r2], sel, dry=False)
    assert again["summary"] == {"runs": 2, "changed": 0, "nothing_to_add": 2, "refused": 0, "added": 0}
    assert [r["status"] for r in again["runs"]] == ["nothing_to_add"] * 2
    assert again["runs"][0]["counts"]["already_in_run"] == 1
    assert (len(audit_actions(db, "testrun.cases_assigned")), len(audit_actions(db, "testrun.cases_added"))) == entries


def test_assign_reports_a_refused_run_and_fills_the_others(project, admin, db):
    a, b = case(admin, "A"), case(admin, "B")
    open1, open2 = new_item(admin, P, "test_run", "open 1"), new_item(admin, P, "test_run", "open 2")
    done = run_of(admin, "closed", {a["key"]: "passed"}, complete=True)
    assert admin.get(f"/projects/{P}/test-runs/{done['key']}/summary")["run"]["state"] == "completed"
    sel = {"source": "keys", "keys": [b["key"]]}
    preview = assign(admin, [open1, done, open2], sel)
    assert preview["ok"] is False and [r["status"] for r in preview["runs"]] == ["added", "refused", "added"]
    assert preview["runs"][1]["error"]["code"] == "locked" and preview["runs"][1]["counts"] is None
    assert n_records(db) == 1  # the dry run reports the refusal and writes nothing
    of_done = lambda: [e for e in audit_actions(db, "testrun.cases_added") if e.entity_id == done["id"]]  # noqa: E731
    entries_of_done = len(of_done())  # its own setup (the one case it was filled with)
    res = assign(admin, [open1, done, open2], sel, dry=False)
    assert res["ok"] is False and res["summary"] == {"runs": 3, "changed": 2, "nothing_to_add": 0, "refused": 1,
                                                    "added": 2}
    assert [r["status"] for r in res["runs"]] == ["added", "refused", "added"]  # in request order
    refused = res["runs"][1]
    assert refused["key"] == done["key"] and refused["added"] == 0 and refused["state"] == "completed"
    assert refused["error"]["code"] == "locked" and done["key"] in refused["error"]["message"]
    assert len(records(admin, open1)) == 1 and len(records(admin, open2)) == 1 and len(records(admin, done)) == 1
    # audit: the two runs have their entries, the refused one has none, one summary names the changed runs only
    added = audit_actions(db, "testrun.cases_added")
    assert {e.entity_id for e in added} == {open1["id"], open2["id"], done["id"]} and len(of_done()) == entries_of_done
    (summary,) = audit_actions(db, "testrun.cases_assigned")
    assert summary.summary == "Assigned test cases to 2 run(s)" and summary.details["refused"] == 1
    assert {str(i) for i in summary.related_ids} == {open1["id"], open2["id"]}
    assert [r["status"] for r in summary.details["runs"]] == ["added", "refused", "added"]
    assert all(done["key"] not in e.summary for e in added if e.entity_id != done["id"])


def test_a_refused_run_leaves_no_live_event_or_notification_behind(project, admin, db):
    from almlight.core import events
    from almlight.modules.identity.models import User
    from almlight.modules.items.models import Item
    from almlight.modules.projects.models import Project
    from almlight.modules.verification import assign as assigning
    from almlight.modules.verification.schemas import SelectionIn

    a, b = case(admin, "A"), case(admin, "B")
    open_run = new_item(admin, P, "test_run", "open")
    closed = run_of(admin, "closed", {a["key"]: "passed"}, complete=True)
    proj = db.execute(select(Project).where(Project.key == P)).scalar_one()
    actor = db.execute(select(User).where(User.username == "admin")).scalar_one()
    out = assigning.assign(db, proj, actor, [closed["key"], open_run["key"]],
                           SelectionIn(source="keys", keys=[b["key"]]), dry_run=False)
    assert [r["status"] for r in out["runs"]] == ["refused", "added"]
    queued = json.dumps([e for key in events._LISTS for e in db.info.get(key, [])], default=str)
    assert open_run["key"] in queued and closed["key"] not in queued  # the refused run's events went with its savepoint
    db.rollback()
    assert db.execute(select(Item).where(Item.key == closed["key"])).scalar_one()


def test_assign_refuses_the_whole_call_for_an_unknown_run_or_source_and_writes_nothing(project, admin, db):
    a = case(admin, "A")
    r1 = new_item(admin, P, "test_run", "R1")
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    for _ in range(6):
        new_item(admin, "PY", "test_run", "filler")
    foreign = new_item(admin, "PY", "test_run", "foreign")
    sel = {"source": "keys", "keys": [a["key"]]}
    before = n_records(db), len(audit_actions(db, "testrun.cases_added"))
    for dry in (True, False):
        assign(admin, [r1, "TR-999"], sel, dry=dry, expect=404)  # an unknown run
        assign(admin, [r1, foreign["id"]], sel, dry=dry, expect=404)  # another project's run
        assign(admin, [r1, a["key"]], sel, dry=dry, expect=404)  # a test case is no run
        assign(admin, [r1], {"source": "keys", "keys": ["TC-999"]}, dry=dry, expect=404)  # an unknown test case
        assign(admin, [r1], {"source": "keys", "keys": [r1["key"]]}, dry=dry, expect=422)  # a run is no test case
        assign(admin, [r1], {"source": "document", "document": "NOPE-1"}, dry=dry, expect=404)
        assign(admin, [r1], {"source": "keys", "keys": [a["key"]], "run": {"runs": [r1["key"]]}}, dry=dry, expect=422)
    assert (n_records(db), len(audit_actions(db, "testrun.cases_added"))) == before
    assert audit_actions(db, "testrun.cases_assigned") == []


def test_assign_checks_the_number_of_runs_and_who_asks(project, admin, team, db):
    a = case(admin, "A")
    runs = [new_item(admin, P, "test_run", f"R{i}") for i in range(21)]
    sel = {"source": "keys", "keys": [a["key"]]}
    assign(admin, runs, sel, expect=422)  # 21 runs
    assign(admin, [], sel, expect=422)
    assert assign(admin, runs[:20], sel, dry=False)["summary"]["changed"] == 20
    assert assign(admin, [runs[0], runs[0]["key"], runs[0]["id"]], sel)["summary"]["runs"] == 1  # one run, three names
    assign(team["viewer"], runs[:1], sel, expect=403)
    assign(team["viewer"], runs[:1], sel, dry=False, expect=403)
    assert assign(team["contributor"], runs[:2], sel)["summary"]["nothing_to_add"] == 2
    admin.post(f"/projects/{P}/test-runs/assign", {"runs": [runs[0]["key"]], "selection": sel, "atomic": True},
               expect=422)  # no atomic flag: the dry run is the check


def test_assign_works_with_every_source_and_takes_the_run_source(project, admin, db):
    w = world_of_runs(admin)
    spec = new_item(admin, P, "specification", "Spec")
    xlink(admin, P, "contains", spec["key"], w["h"]["key"])
    t1, t2 = new_item(admin, P, "test_run", "T1"), new_item(admin, P, "test_run", "T2")
    from_doc = assign(admin, [t1, t2], {"source": "document", "document": spec["key"]}, dry=False)
    assert from_doc["source"] == "document" and from_doc["summary"]["added"] == 2
    from_query = assign(admin, [t1], {"source": "query", "query": {"q": "re-tested"}}, dry=False)
    assert from_query["source"] == "query" and from_query["runs"][0]["added"] == 1
    t3, t4 = new_item(admin, P, "test_run", "T3"), new_item(admin, P, "test_run", "T4")
    regress = assign(admin, [t3, t4], from_runs(release=w["rel"]["key"], results=["failed"]), dry=False)
    assert regress["source"] == "run" and regress["summary"]["added"] == 2  # only the case still failing, in both
    assert {r["origin"]["key"] for r in records(admin, t3)} == {w["a"]["key"]} and len(records(admin, t4)) == 1
    # a source run in the list of target runs is refused for that run only
    mixed = assign(admin, [t3, w["a"]], from_runs(runs=[w["a"]["key"]]))
    assert [r["status"] for r in mixed["runs"]] == ["added", "refused"]  # t3 holds only the failing case
    assert "itself" in mixed["runs"][1]["error"]["message"] and mixed["runs"][1]["error"]["code"] == "validation_failed"


def test_assign_processes_the_runs_in_ascending_id_order_and_reports_a_conflict_per_run(project, admin, db, monkeypatch):
    from almlight.core.errors import Conflict
    from almlight.modules.verification import assign as assigning
    from almlight.modules.verification import selection

    a = case(admin, "A")
    runs = [new_item(admin, P, "test_run", f"R{i}") for i in range(5)]
    order: list[str] = []
    real = selection.apply

    def spy(db_, project_, actor, run, src, **kwargs):
        order.append(str(run.id))
        if run.key == runs[2]["key"]:
            raise Conflict("The data was changed at the same time by someone else — reload and try again")
        return real(db_, project_, actor, run, src, **kwargs)

    monkeypatch.setattr(assigning.selection, "apply", spy)
    res = assign(admin, list(reversed(runs)), {"source": "keys", "keys": [a["key"]]}, dry=False)
    assert order == sorted(order) and len(order) == 5  # the same lock order for every caller
    assert [r["key"] for r in res["runs"]] == [r["key"] for r in reversed(runs)]  # the report keeps the request order
    statuses = {r["key"]: r for r in res["runs"]}
    assert statuses[runs[2]["key"]]["status"] == "refused" and statuses[runs[2]["key"]]["error"]["code"] == "conflict"
    assert sum(1 for r in res["runs"] if r["status"] == "added") == 4 and res["ok"] is False
    assert len(records(admin, runs[2])) == 0 and len(records(admin, runs[4])) == 1


def test_assign_errors_are_german_in_german(project, admin):
    a = case(admin, "A")
    done = run_of(admin, "closed", {a["key"]: "passed"}, complete=True)
    res = assign(admin, [done], {"source": "keys", "keys": [a["key"]]}, headers={"Accept-Language": "de"})
    assert "gesperrt" in res["runs"][0]["error"]["message"] or "eingefroren" in res["runs"][0]["error"]["message"]
    assert "frozen" not in res["runs"][0]["error"]["message"]
    err = admin.post(f"/projects/{P}/test-runs/assign?dry_run=true", {
        "runs": [done["key"]], "selection": {"source": "run", "run": {"runs": [done["key"]], "release": "REL-1"}}},
        expect=422, headers={"Accept-Language": "de"})
    assert err["error"]["message"].startswith("Geben Sie entweder frühere Testläufe")


# --- 4. roll-up on a plan -------------------------------------------------------------------------------------------


def test_the_plan_of_a_release_rolls_up_what_the_planned_runs_say(project, admin):
    rel, s1, s2 = tree(admin)
    f, g, h = case(admin, "F"), case(admin, "G"), case(admin, "H")
    plan_into(admin, h, rel)  # planned, and run in neither sprint
    a = run_of(admin, "A", {f["key"]: "failed", g["key"]: "passed"}, plan=s1, run_kind="regression")
    plan_into(admin, g, s1)
    before = plan_of(admin, rel)["verification"]
    assert before["status"] == "failed"
    assert before["cases"] == {"total": 3, "passed": 1, "failed": 1, "retest": 0, "not_run": 1, "executed": 2,
                               "pct_passed": 33}
    assert before["runs"] == {"total": 1, "by_kind": {"regression": 1}} and before["hidden"] == {"cases": 0, "runs": 0}
    # the re-test passes in the second sprint: the release (scope = both sprints) moves, sprint 1 does not
    b = run_of(admin, "B", {f["key"]: "passed", h["key"]: "passed"}, plan=s2, run_kind="manual")
    after = plan_of(admin, rel)["verification"]
    assert after["status"] == "passed" and after["cases"]["passed"] == 3 and after["cases"]["executed"] == 3
    assert after["cases"]["pct_passed"] == 100 and after["runs"]["by_kind"] == {"manual": 1, "regression": 1}
    assert plan_of(admin, s1)["verification"]["status"] == "failed"  # sprint 1 on its own: F is still failed there
    assert plan_of(admin, s2)["verification"]["cases"] == {"total": 2, "passed": 2, "failed": 0, "retest": 0,
                                                           "not_run": 0, "executed": 2, "pct_passed": 100}
    # the detail has the runs and the failing cases; a plan of the list and the timeline have no block
    detail = plan_of(admin, s1)["verification"]
    assert [r["key"] for r in detail["run_rows"]] == [a["key"]]
    assert detail["run_rows"][0] == {"key": a["key"], "title": "A", "run_kind": "regression", "state": "planned",
                                     "state_label": "Planned", "total": 2, "executed": 2, "passed": 1, "failed": 1,
                                     "not_run": 0}
    assert [(x["key"], x["run"], x["result"]) for x in detail["failing"]] == [(f["key"], a["key"], "failed")]
    assert detail["failing_total"] == 1 and "run_rows" not in before["runs"]
    assert all("run_rows" not in c["verification"] for c in plan_of(admin, rel)["child_plans"])  # compact per child
    assert {c["key"]: c["verification"]["status"] for c in plan_of(admin, rel)["child_plans"]} == {
        s1["key"]: "failed", s2["key"]: "passed"}
    assert all("verification" not in r for r in admin.get(f"/projects/{P}/plans")["releases"])
    assert "verification" not in json.dumps(admin.get(f"/projects/{P}/timeline"))
    assert b["key"] and all("verification" not in r for r in admin.get(f"/projects/{P}/plans")["releases"])


def test_a_case_in_two_runs_counts_once_and_a_planned_case_without_a_run_is_not_run(project, admin):
    rel, s1, s2 = tree(admin)
    f, idle = case(admin, "F"), case(admin, "idle")
    run_of(admin, "A", {f["key"]: "passed"}, plan=s1)
    run_of(admin, "B", {f["key"]: "passed"}, plan=s2)
    plan_into(admin, f, s1)
    plan_into(admin, f, s2)  # the case is planned into both sprints too
    plan_into(admin, idle, rel)
    elsewhere = run_of(admin, "elsewhere", {idle["key"]: "passed"})  # passed, but in a run that is not in the release
    assert elsewhere["key"]
    block = plan_of(admin, rel)["verification"]
    assert block["cases"]["total"] == 2 and block["cases"]["passed"] == 1 and block["cases"]["not_run"] == 1
    assert block["status"] == "not_run"  # verified "for this release" means executed in its runs
    assert block["runs"]["total"] == 2


def test_a_case_planned_into_two_unrelated_releases_is_rolled_up_in_each_by_its_own_runs_only(project, admin):
    one, two = release(admin, "Release 1.0"), release(admin, "Release 2.0")  # siblings: neither is part of the other
    f, g, h, k = case(admin, "F"), case(admin, "G"), case(admin, "H"), case(admin, "K")
    for rel in (one, two):
        plan_into(admin, f, rel)  # F is planned into both releases itself
    plan_into(admin, k, one)  # K only into the first, and never run
    a = run_of(admin, "R1 run", {f["key"]: "passed", g["key"]: "passed"}, plan=one)
    b = run_of(admin, "R2 run", {f["key"]: "failed", h["key"]: "passed"}, plan=two)
    r1, r2 = plan_of(admin, one)["verification"], plan_of(admin, two)["verification"]
    # release 1.0: F and G passed, K is planned and not run
    assert r1["cases"] == {"total": 3, "passed": 2, "failed": 0, "retest": 0, "not_run": 1, "executed": 2,
                           "pct_passed": 67}
    assert r1["status"] == "not_run" and r1["runs"]["total"] == 1
    # release 2.0: F failed there although it passed in 1.0, H passed; K and G do not exist in this release
    assert r2["cases"] == {"total": 2, "passed": 1, "failed": 1, "retest": 0, "not_run": 0, "executed": 2,
                           "pct_passed": 50}
    assert r2["status"] == "failed" and r2["runs"]["total"] == 1
    assert [r["key"] for r in plan_of(admin, one)["verification"]["run_rows"]] == [a["key"]]
    assert [r["key"] for r in plan_of(admin, two)["verification"]["run_rows"]] == [b["key"]]
    assert [x["key"] for x in plan_of(admin, two)["verification"]["failing"]] == [f["key"]]
    assert plan_of(admin, one)["verification"]["failing"] == []  # 1.0 is not dragged down by the failure in 2.0
    # the history of F keeps both records apart and can be read per release
    assert history(admin, f)["total"] == 2
    assert [i["run"]["key"] for i in history(admin, f, f"?release={one['key']}")["items"]] == [a["key"]]
    assert [i["result"] for i in history(admin, f, f"?release={two['key']}")["items"]] == ["failed"]
    # negative: a release that only the other release's run covers shows nothing of it
    three = release(admin, "Release 3.0")
    assert plan_of(admin, three)["verification"]["cases"]["total"] == 0
    assert plan_of(admin, three)["verification"]["status"] == "none"


def test_two_runs_in_the_same_release_with_the_same_case_keep_a_record_each_and_the_release_counts_it_once(
        project, admin):
    rel, other = release(admin, "Release 1.0"), release(admin, "Release 2.0")
    f, g = case(admin, "F"), case(admin, "G")
    first = run_of(admin, "First run", {f["key"]: "failed", g["key"]: "passed"}, plan=rel)
    second = run_of(admin, "Second run", {f["key"]: "passed"}, plan=rel)  # the re-test of F, in the same release node
    # each run has its own record of F, with its own result, and the runs do not touch each other
    (rec_first,) = [r for r in records(admin, first) if r["test_case"] == f["key"]]
    (rec_second,) = records(admin, second)
    assert rec_first["id"] != rec_second["id"] and (rec_first["result"], rec_second["result"]) == ("failed", "passed")
    assert rec_first["comment"] == "failed in First run" and rec_second["comment"] == "passed in Second run"
    assert len(records(admin, first)) == 2 and len(records(admin, second)) == 1
    # the case was executed twice in this release, so its history there has both records
    assert {i["run"]["key"]: i["result"] for i in history(admin, f, f"?release={rel['key']}")["items"]} == {
        first["key"]: "failed", second["key"]: "passed"}
    # the release counts F once and takes the latest executed result: the re-test passed
    block = plan_of(admin, rel)["verification"]
    assert block["cases"] == {"total": 2, "passed": 2, "failed": 0, "retest": 0, "not_run": 0, "executed": 2,
                              "pct_passed": 100}
    assert block["status"] == "passed" and block["runs"]["total"] == 2
    assert {r["key"] for r in plan_of(admin, rel)["verification"]["run_rows"]} == {first["key"], second["key"]}
    # negative: the order decides, not the number of passes — a failure after a pass makes the release fail
    third = run_of(admin, "Third run", {f["key"]: "failed"}, plan=rel)
    block = plan_of(admin, rel)["verification"]
    assert block["status"] == "failed" and block["cases"]["total"] == 2 and block["cases"]["failed"] == 1
    assert block["cases"]["passed"] == 1 and block["runs"]["total"] == 3
    assert history(admin, f, f"?release={rel['key']}")["total"] == 3 and third["key"]
    # and a release that has none of these runs is untouched
    assert plan_of(admin, other)["verification"]["status"] == "none"


def test_blocked_counts_as_failed_skipped_as_not_run_and_an_edited_case_reads_retest(project, admin):
    rel, s1, _ = tree(admin)
    a, b, c_ = case(admin, "A"), case(admin, "B"), case(admin, "C")
    run_of(admin, "R", {a["key"]: "blocked", b["key"]: "skipped", c_["key"]: "passed"}, plan=s1)
    block = plan_of(admin, rel)["verification"]
    assert (block["cases"]["failed"], block["cases"]["not_run"], block["cases"]["passed"]) == (1, 1, 1)
    assert block["status"] == "failed"
    only_c = release(admin, "Only C")
    run_of(admin, "R2", {c_["key"]: "passed"}, plan=only_c)
    assert plan_of(admin, only_c)["verification"]["status"] == "passed"
    admin.patch(f"/projects/{P}/items/{c_['key']}", {"description": "edited after the pass"})
    retest = plan_of(admin, only_c)["verification"]
    assert retest["status"] == "retest" and retest["cases"]["retest"] == 1 and retest["cases"]["passed"] == 0


def test_the_block_is_absent_where_the_model_cannot_plan_runs_and_empty_where_nothing_is_planned(project, admin):
    rel = release(admin, "Empty")
    assert plan_of(admin, rel)["verification"] == {
        "status": "none", "cases": {"total": 0, "passed": 0, "failed": 0, "retest": 0, "not_run": 0, "executed": 0,
                                    "pct_passed": 0},
        "runs": {"total": 0, "by_kind": {}}, "hidden": {"cases": 0, "runs": 0}, "run_rows": [], "failing": [],
        "failing_total": 0}
    cfg = admin.get(f"/projects/{P}/config")["config"]
    no_run_type = json.loads(json.dumps(cfg))
    no_run_type["semantics"]["test_run_type"] = None
    admin.put(f"/projects/{P}/config", {"config": no_run_type})
    assert "verification" not in plan_of(admin, rel)  # absent, not {"enabled": false}
    cannot_plan = json.loads(json.dumps(cfg))
    planned = next(lt for lt in cannot_plan["link_types"] if lt["key"] == "planned_in")
    planned["sources"] = ["task"]
    admin.put(f"/projects/{P}/config", {"config": cannot_plan})
    assert "verification" not in plan_of(admin, rel)
    admin.put(f"/projects/{P}/config", {"config": cfg})
    assert "verification" in plan_of(admin, rel)


def test_hidden_cases_and_runs_count_as_not_run_and_are_never_named(world, admin):
    w = world
    rel = w["rel"]
    bump(admin, "BBB", "test_run")
    ta = w["ta"]
    bump(admin, "AAA", "test_run", 3)  # the keys of AAA's runs differ from BBB's "Beta run"
    a_run = run_of(admin, "Alpha run", {ta["key"]: "passed"}, project="AAA", plan=rel)
    b_run = admin.get("/projects/BBB/items?type=test_run")["items"][0]  # "Beta run": tb passed
    assert b_run["title"] == "Beta run" and b_run["key"] != a_run["key"]
    xlink(admin, "BBB", "planned_in", b_run["key"], f"AAA:{rel['key']}")
    xlink(admin, "BBB", "planned_in", w["tb"]["key"], f"AAA:{rel['key']}")
    sprint = new_item(admin, "AAA", "release", "Alpha sprint", fields={"kind": "iteration"})
    xlink(admin, "AAA", "part_of", sprint["key"], rel["key"])
    xlink(admin, "BBB", "planned_in", w["tb"]["key"], f"AAA:{sprint['key']}")  # the same hidden case, planned twice
    seen = plan_of(w["a_only"], rel, "AAA")
    both = plan_of(w["both"], rel, "AAA")
    block, full = seen["verification"], both["verification"]
    no_leak(seen, w)
    assert block["hidden"] == {"cases": 1, "runs": 1}  # once, however often it is planned
    assert block["cases"]["total"] == 2 and block["cases"]["passed"] == 1 and block["cases"]["not_run"] == 1
    assert block["status"] != "passed" and block["status"] == "not_run"  # a person who cannot see all is never told "passed"
    assert [r["key"] for r in block["run_rows"]] == [a_run["key"]] and block["runs"]["total"] == 1
    assert full["hidden"] == {"cases": 0, "runs": 0}
    assert full["cases"]["total"] == 2 and full["cases"]["passed"] == 2 and full["status"] == "passed"
    assert full["runs"]["total"] == 2
    assert {r["key"] for r in full["run_rows"]} == {a_run["key"], b_run["key"]}
    assert next(r for r in full["run_rows"] if r["key"] == b_run["key"])["project"] == "BBB"
    # the progress figure keeps its own rule: what the reader cannot read is dropped, not counted
    assert both["total"] - seen["total"] == 3 and seen["total"] == len(seen["items"])
    assert not any(i["key"] in w["bkeys"] for i in seen["items"])
    # failing cases of another project carry their project; a hidden failure is never listed
    failing = run_of(admin, "Beta failing", {w["tb"]["key"]: "failed"}, project="BBB")
    xlink(admin, "BBB", "planned_in", failing["key"], f"AAA:{rel['key']}")
    assert plan_of(w["a_only"], rel, "AAA")["verification"]["failing"] == []
    listed = plan_of(w["both"], rel, "AAA")["verification"]["failing"]
    assert [(x["project"], x["key"]) for x in listed] == [("BBB", w["tb"]["key"])]
    assert SECRET not in json.dumps(plan_of(w["a_only"], rel, "AAA"))


def test_a_hidden_run_alone_keeps_the_status_off_passed(world, admin):
    w = world
    rel = w["rel"]
    bump(admin, "AAA", "test_run", 3)
    run_of(admin, "Alpha run", {w["ta"]["key"]: "passed"}, project="AAA", plan=rel)
    assert plan_of(w["a_only"], rel, "AAA")["verification"]["status"] == "passed"
    b_run = admin.get("/projects/BBB/items?type=test_run")["items"][0]
    xlink(admin, "BBB", "planned_in", b_run["key"], f"AAA:{rel['key']}")  # a run of a project Ann cannot read
    seen = plan_of(w["a_only"], rel, "AAA")["verification"]
    assert seen["hidden"] == {"cases": 0, "runs": 1} and seen["cases"]["total"] == 1
    assert seen["status"] == "not_run"  # nothing is hidden among the cases, but a run's cases are unknowable
    assert plan_of(w["both"], rel, "AAA")["verification"]["status"] == "passed"
    # and when only hidden things are planned the status is not "none" either
    lone = new_item(admin, "AAA", "release", "Alpha lone")
    xlink(admin, "BBB", "planned_in", b_run["key"], f"AAA:{lone['key']}")
    assert plan_of(w["a_only"], lone, "AAA")["verification"]["status"] == "not_run"
    assert plan_of(w["both"], lone, "AAA")["verification"]["status"] == "passed"


def test_the_roll_up_reads_the_same_rule_as_the_requirement_status(project, admin):
    """One counting rule: a case's status on a plan equals the status a requirement it verifies would get from the
    runs of that plan (``pick_latest`` / ``test_case_status``), here for a result on an older version."""
    rel = release(admin, "R")
    tc = case(admin, "Range")
    req = new_item(admin, P, "system_requirement", "Req")
    xlink(admin, P, "verifies", tc["key"], req["key"])
    run_of(admin, "R1", {tc["key"]: "passed"}, plan=rel)
    admin.patch(f"/projects/{P}/items/{tc['key']}", {"description": "changed"})
    assert admin.get(f"/projects/{P}/items/{req['key']}/verification")["status"] == "retest"
    assert plan_of(admin, rel)["verification"]["status"] == "retest"
    run_of(admin, "R2", {tc["key"]: "passed"}, plan=rel)  # a fresh pass on the current version wins
    assert admin.get(f"/projects/{P}/items/{req['key']}/verification")["status"] == "passed"
    assert plan_of(admin, rel)["verification"]["status"] == "passed"


def test_the_roll_up_of_a_large_tree_stays_within_its_budget(project, admin, db):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import text

    from almlight.modules.items.models import Item
    from almlight.modules.projects.access import SYSTEM_READER
    from almlight.modules.projects.models import Project
    from almlight.modules.verification import rollup

    rel, s1, s2 = tree(admin)
    cases = [uuid.UUID(case(admin, f"case {i}")["id"]) for i in range(500)]
    runs = [new_item(admin, P, "test_run", f"run {i}", fields={"run_kind": "regression"}) for i in range(20)]
    for i, run in enumerate(runs):
        plan_into(admin, run, (s1, s2)[i % 2])
    now = datetime.now(UTC)
    for i, run in enumerate(runs):  # 20 runs x 500 records
        for n, cid in enumerate(cases):
            db.add(Record(run_id=uuid.UUID(run["id"]), test_case_id=cid, test_case_version_no=1, test_case_revision="A",
                          result=("failed", "passed", "passed", "blocked", "not_run")[(i + n) % 5],
                          executed_at=now - timedelta(minutes=i * 7 + n % 13)))
    db.commit()
    for table in ("items", "test_records"):  # what autovacuum does soon after a bulk load: fresh statistics
        db.execute(text(f"ANALYZE {table}"))
    db.commit()
    proj = db.execute(select(Project).where(Project.key == P)).scalar_one()
    pairs = db.execute(select(Item, Item.id).where(Item.id.in_([uuid.UUID(r["id"]) for r in runs]))).all()
    elapsed = []
    for _ in range(3):  # the best of three: the first call also warms the connection
        start = time.perf_counter()
        block = rollup.release_verification(db, proj, pairs, with_items=True, viewer=SYSTEM_READER)
        elapsed.append(time.perf_counter() - start)
    assert block["runs"]["total"] == 20 and block["cases"]["total"] == 500
    assert sum(r["total"] for r in block["run_rows"]) == 10_000 and len(block["failing"]) <= 50
    assert block["failing_total"] > 50
    assert min(elapsed) < 0.150, f"{min(elapsed) * 1000:.0f} ms for 20 runs x 500 records"
    assert rel and plan_of(admin, rel)["verification"]["cases"]["total"] == 500


# --- fix wave: one counting rule in the selection, the origin in the exports, bounded reads -------------------------


def pinned_run_of(c, tc, title):
    """A run whose record of ``tc`` is pinned to the version ``tc`` has now."""
    run = new_item(c, P, "test_run", title)
    c.post(f"/projects/{P}/test-runs/{run['key']}/selection?dry_run=false",
           {"source": "keys", "keys": [tc["key"]], "pin": True})
    return run


def execute(c, run, tc, result, project=P):
    rec = next(r for r in records(c, run, project) if r["test_case"] == tc["key"])
    c.patch(f"/projects/{project}/test-runs/{run['key']}/records/{rec['id']}", {"result": result})


def test_the_selection_and_the_roll_up_agree_on_a_result_for_an_older_version(project, admin):
    """The result on the current version counts, whatever was executed later on an older one (ADR-0037 decision 7)."""
    rel = release(admin, "R")
    tc = case(admin, "Range")
    old = pinned_run_of(admin, tc, "frozen on version 1")  # executes version 1 ... later
    admin.patch(f"/projects/{P}/items/{tc['key']}", {"description": "now version 2"})
    current = run_of(admin, "on the current version", {tc["key"]: "passed"}, plan=rel)
    plan_into(admin, old, rel)
    execute(admin, old, tc, "failed")  # the newest result of all, on the older version
    assert plan_of(admin, rel)["verification"]["cases"]["passed"] == 1  # the roll-up: passed on version 2
    target = new_item(admin, P, "test_run", "Regression")
    failed = pick(admin, target, from_runs(release=rel["key"], results=["failed"]))
    assert failed["candidates"] == []  # the same case is not "failed" for the selection either
    passed = pick(admin, target, from_runs(release=rel["key"], results=["passed"]))
    assert [c["key"] for c in passed["candidates"]] == [tc["key"]]
    assert passed["candidates"][0]["origin"]["run"] == current["key"] and passed["candidates"][0]["origin"]["version_no"] == 2
    # without a result on the current version the older one still decides, as the roll-up reads it ("retest")
    only_old = from_runs(runs=[old["key"]], results=["failed"])
    assert [c["key"] for c in pick(admin, target, only_old)["candidates"]] == [tc["key"]]


def test_skipped_is_not_run_for_the_selection_as_everywhere_else(project, admin):
    rel = release(admin, "R")
    skipped, idle, green = case(admin, "skipped"), case(admin, "idle"), case(admin, "green")
    run_of(admin, "R1", {skipped["key"]: "skipped", idle["key"]: "not_run", green["key"]: "passed"}, plan=rel)
    assert plan_of(admin, rel)["verification"]["cases"]["not_run"] == 2  # skipped folds into not run
    target = new_item(admin, P, "test_run", "Regression")
    keys_of = lambda results: sorted(c["key"] for c in pick(admin, target, from_runs(  # noqa: E731
        release=rel["key"], results=results))["candidates"])
    assert keys_of(["not_run"]) == sorted([skipped["key"], idle["key"]])  # reachable the way the roll-up counts it
    assert keys_of(["skipped"]) == [skipped["key"]]  # and by its own name
    assert keys_of(["passed"]) == [green["key"]] and keys_of(["failed"]) == []


def test_the_origin_run_is_in_every_export(project, admin, monkeypatch):
    import io

    import reportlab.platypus as platypus
    from openpyxl import load_workbook

    w = world_of_runs(admin)
    target = new_item(admin, P, "test_run", "Regression")
    pick(admin, target, from_runs(runs=[w["a"]["key"]], results=["failed"]), dry=False)
    manual = case(admin, "added by hand")
    admin.post(f"/projects/{P}/test-runs/{target['key']}/records", {"test_cases": [manual["key"]]})
    base = f"/projects/{P}/test-runs/{target['key']}"
    model = admin.get(f"{base}/export.json")
    by_case = {r["test_case"]: r for r in model["records"]}
    assert by_case[w["f"]["key"]]["source_run"] == w["a"]["key"] and by_case[w["g"]["key"]]["source_run"] == w["a"]["key"]
    assert by_case[manual["key"]]["source_run"] is None and by_case[w["f"]["key"]]["specification"] is None
    assert "origin" in by_case[w["f"]["key"]] and isinstance(by_case[w["f"]["key"]]["origin"], dict)  # field hashes stay
    rows = list(csv.DictReader(io.StringIO(admin.c.get(f"/api/v1{base}/export.csv").content.decode("utf-8-sig"))))
    assert {r["test_case"]: r["source_run"] for r in rows} == {
        w["f"]["key"]: w["a"]["key"], w["g"]["key"]: w["a"]["key"], manual["key"]: ""}
    xlsx = admin.c.get(f"/api/v1{base}/export.xlsx").content
    sheet = list(load_workbook(io.BytesIO(xlsx))["Records"].iter_rows(values_only=True))
    col = sheet[0].index("source_run")
    assert sorted(str(r[col]) for r in sheet[1:]) == sorted([w["a"]["key"], w["a"]["key"], "None"])
    # the filled-in file still imports: the columns are read by name
    back = admin.post(f"{base}/import-results", data={"dry_run": "true"},
                      files={"file": ("r.xlsx", io.BytesIO(xlsx), "application/octet-stream")})
    assert back["run_verified"] is True and back["counts"].get("error", 0) == 0 and back["rows"] == 3
    # the PDF names it in the header block
    texts: list[str] = []

    class Spy(platypus.Paragraph):
        def __init__(self, text, *a, **k):
            texts.append(str(text))
            super().__init__(text, *a, **k)

    monkeypatch.setattr(platypus, "Paragraph", Spy)
    assert admin.c.get(f"/api/v1{base}/export.pdf").status_code == 200
    assert any(f"run {w['a']['key']} (2)" in t for t in texts)


def test_a_selection_from_a_release_reads_at_most_so_many_runs_and_cuts_the_candidates(project, admin, monkeypatch):
    from almlight.modules.verification import selection

    rel = release(admin, "R")
    cases = [case(admin, f"case {i}") for i in range(3)]
    for i in range(3):
        run_of(admin, f"R{i}", {cases[i]["key"]: "failed"}, plan=rel)
    target = new_item(admin, P, "test_run", "Regression")
    body = from_runs(release=rel["key"], results=["failed"])
    monkeypatch.setattr(selection, "MAX_SOURCE_RUNS", 2)
    refused = pick(admin, target, body, expect=422)
    assert "at most 2 test runs" in refused["error"]["message"]
    german = admin.post(f"/projects/{P}/test-runs/{target['key']}/selection?dry_run=true", body, expect=422,
                         headers={"Accept-Language": "de"})
    assert german["error"]["message"] == "Eine Lauf-Auswahl liest höchstens 2 Testläufe"
    monkeypatch.setattr(selection, "MAX_SOURCE_RUNS", 100)
    full = pick(admin, target, body)
    assert len(full["candidates"]) == 3 and full["truncated"] is False
    monkeypatch.setattr(selection, "MAX_QUERY", 2)  # the query source cuts the same way
    cut = pick(admin, target, body)
    assert len(cut["candidates"]) == 2 and cut["truncated"] is True
    assert [c["key"] for c in cut["candidates"]] == [cases[0]["key"], cases[1]["key"]]  # item order, the first ones
    done = pick(admin, target, body, dry=False)
    assert done["added"] == 2 and done["truncated"] is True


def test_assign_reads_the_source_once_for_all_runs(project, admin, monkeypatch):
    from almlight.modules.io import document_snapshot
    from almlight.modules.verification import selection

    w = world_of_runs(admin)
    targets = [new_item(admin, P, "test_run", f"T{i}") for i in range(5)]
    scans = []
    real_scan = selection._read_deciding
    monkeypatch.setattr(selection, "_read_deciding", lambda *a, **k: scans.append(1) or real_scan(*a, **k))
    for dry in (True, False):
        scans.clear()
        res = assign(admin, targets, from_runs(release=w["rel"]["key"], results=["failed"]), dry=dry)
        assert res["summary"]["added"] == 5 and res["ok"] is True  # the one case still failing, in each of five runs
        assert len(scans) == 1  # the earlier runs are scanned once, not once per target run (and once to validate)
    snapshots = []
    real_snap = document_snapshot.build_snapshot
    monkeypatch.setattr(document_snapshot, "build_snapshot", lambda *a, **k: snapshots.append(1) or real_snap(*a, **k))
    spec = new_item(admin, P, "specification", "Spec")
    xlink(admin, P, "contains", spec["key"], w["h"]["key"])
    more = [new_item(admin, P, "test_run", f"D{i}") for i in range(4)]
    res = assign(admin, more, {"source": "document", "document": spec["key"]}, dry=False)
    assert res["summary"]["added"] == 4 and len(snapshots) == 1
    # a run that is itself one of the source runs gets its own reading, and the others do not see its new records
    fresh = new_item(admin, P, "test_run", "Fresh")
    mixed = assign(admin, [w["a"], fresh], from_runs(release=w["rel"]["key"]), dry=True)
    assert [(r["status"], r["added"]) for r in mixed["runs"]] == [("nothing_to_add", 0), ("added", 3)]


def test_a_large_release_rolls_up_from_two_rows_per_case_not_from_every_record(project, admin, db):
    """10 sprints, 15 runs of 3000 records: the figures are aggregated in the database, so the cost follows the
    number of cases and runs, not the number of records."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import insert, text

    from almlight.modules.items.models import Item
    from almlight.modules.projects.access import SYSTEM_READER
    from almlight.modules.projects.models import Project
    from almlight.modules.verification import rollup

    rel = release(admin, "R")
    sprints = [release(admin, f"S{i}", fields={"kind": "iteration"}) for i in range(10)]
    for sp in sprints:
        xlink(admin, P, "part_of", sp["key"], rel["key"])
    seed_case = case(admin, "seed")
    db.execute(text(
        "INSERT INTO items (id, project_id, type_key, key, seq, title, description, fields, applicability, attachments,"
        " state, revision, iteration, version_no, created_by, created_at, updated_by, updated_at)"
        " SELECT gen_random_uuid(), project_id, type_key, 'TCX-' || g, seq + g, 'bulk ' || g, description, fields,"
        " applicability, attachments, state, revision, iteration, version_no, created_by, created_at, updated_by,"
        " updated_at FROM items, generate_series(1, 2999) g WHERE id = :id"), {"id": uuid.UUID(seed_case["id"])})
    db.commit()
    case_ids = list(db.execute(select(Item.id).where(Item.type_key == "test_case")).scalars())
    assert len(case_ids) == 3000
    runs = [new_item(admin, P, "test_run", f"run {i}", fields={"run_kind": "regression"}) for i in range(15)]
    for i, run in enumerate(runs):
        plan_into(admin, run, sprints[i % 10])
    now = datetime.now(UTC)
    results = ("failed", "passed", "passed", "blocked", "not_run", "skipped")
    db.execute(insert(Record), [
        {"run_id": uuid.UUID(run["id"]), "test_case_id": cid, "test_case_version_no": 1, "test_case_revision": "A",
         "result": results[(i + n) % 6], "executed_at": now - timedelta(minutes=i * 7 + n % 13)}
        for i, run in enumerate(runs) for n, cid in enumerate(case_ids)])
    db.commit()
    for table in ("items", "test_records"):  # what autovacuum does a minute after a bulk load: fresh statistics
        db.execute(text(f"ANALYZE {table}"))
    db.commit()
    proj = db.execute(select(Project).where(Project.key == P)).scalar_one()
    pairs = db.execute(select(Item, Item.id).where(Item.id.in_([uuid.UUID(r["id"]) for r in runs]))).all()
    elapsed = []
    for _ in range(3):
        start = time.perf_counter()
        block = rollup.release_verification(db, proj, pairs, with_items=True, viewer=SYSTEM_READER)
        elapsed.append(time.perf_counter() - start)
    assert block["runs"]["total"] == 15 and block["cases"]["total"] == 3000
    assert sum(r["total"] for r in block["run_rows"]) == 45_000 and block["failing_total"] > 50
    # 4.5x the records of the 150 ms test above (measured 110-150 ms): a budget that scales with them, not a loose one
    assert min(elapsed) < 0.300, f"{[round(e * 1000) for e in elapsed]} ms for 15 runs x 3000 records"
    # the figures are those of the one counting rule: each case's newest executed result, read from all its records
    from almlight.modules.verification import service

    recs = db.execute(select(Record).where(Record.run_id.in_([uuid.UUID(r["id"]) for r in runs]),
                                           Record.result != "not_run")
                      .order_by(Record.executed_at.desc().nulls_last(), Record.id)).scalars().all()
    per_case: dict = {}
    for rec in recs:
        per_case.setdefault(rec.test_case_id, []).append(rec)
    expected = {"passed": 0, "failed": 0, "retest": 0, "not_run": 3000 - len(per_case)}
    for rs in per_case.values():
        expected[service.test_case_status(service.pick_latest(rs, 1), 1)] += 1
    assert {k: block["cases"][k] for k in expected} == expected
