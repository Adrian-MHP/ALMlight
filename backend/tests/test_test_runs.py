"""Test runs: selection (keys, document live / on a baseline, query), pinning, removal, metrics, exports, run templates
and run parameters. Everything runs through the API of a project made from the ``systems_engineering`` template."""

import io
import json
import uuid
from datetime import UTC, datetime

import pytest
from conftest import approve, new_item
from openpyxl import load_workbook
from sqlalchemy import select, text

from almlight.modules.items.models import Item
from almlight.modules.verification import selection
from almlight.modules.verification.models import TestRecord as Record

STEPS = [{"step": "s1", "expected": "e1"}, {"step": "s2", "expected": "e2"}]


def tc_item(c, project, title, steps=None, parent=None, **extra):
    fields = {"test_steps": STEPS if steps is None else steps, **extra.pop("fields", {})}
    return new_item(c, project, "test_case", title, fields=fields, parent=parent, **extra)


def far(api, project, type_, title, fields=None, parent=None, n=12):
    """An item of another project whose key (prefix and number) no item of the test project has."""
    for i in range(n - 1):
        new_item(api, project, type_, f"filler {i}")
    return new_item(api, project, type_, title, fields=fields or {}, parent=parent)


def mk_run(c, project, title="Run", **fields):
    return new_item(c, project, "test_run", title, fields=fields)


def sel(c, project, run, body, dry=False, expect=(200, 201)):
    return c.post(f"/projects/{project}/test-runs/{run['key']}/selection?dry_run={'true' if dry else 'false'}",
                  body, expect=expect)


def recs(c, project, run):
    return c.get(f"/projects/{project}/test-runs/{run['key']}/records")


def patch(c, project, run, rec, body, expect=200):
    return c.patch(f"/projects/{project}/test-runs/{run['key']}/records/{rec['id']}", body, expect=expect)


def world(c, project):
    """A specification with a section: tc1, [section: tc2], tc3 (document order tc1, tc2, tc3)."""
    spec = new_item(c, project, "specification", "Test spec")
    tc1 = tc_item(c, project, "T1", parent=spec["key"])
    head = new_item(c, project, "heading", "Section", parent=spec["key"])
    tc2 = tc_item(c, project, "T2", parent=head["key"])
    tc3 = tc_item(c, project, "T3", parent=spec["key"])
    return spec, tc1, tc2, tc3


def raw(api, url):
    """The HTTP response itself (the helper's ``get`` returns the parsed body for a JSON download)."""
    return api.c.get("/api/v1" + url)


def by_case(records):
    return {r["test_case"]: r for r in records}


def keys(res):
    return [x["key"] for x in res["candidates"]]


def status_of(res):
    return {x["key"]: x["status"] for x in res["candidates"]}


# --- selection: keys ------------------------------------------------------------------------------------------------


def test_keys_selection_dedup_foreign_and_non_test_case(team, project, admin):
    c = team["contributor"]
    p = f"/projects/{project}"
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    req = new_item(c, project, "system_requirement", "R")
    out = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [tc["key"], tc["key"], tc["key"].lower()]})
    assert len(out) == 1  # the same key twice in one request used to be a 500
    c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [req["key"]]}, expect=422)
    c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": ["TC-9999"]}, expect=404)
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    foreign = far(admin, "PY", "test_case", "Foreign")
    c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [foreign["key"]]}, expect=404)
    assert len(recs(c, project, run)) == 1


def test_add_is_refused_for_items_that_are_no_test_run(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    req, tc = new_item(c, project, "system_requirement", "R"), tc_item(c, project, "T")
    c.get(f"{p}/test-runs/{req['key']}/records", expect=404)
    c.post(f"{p}/test-runs/{req['key']}/records", {"test_cases": [tc["key"]]}, expect=404)
    c.post(f"{p}/test-runs/{req['key']}/selection", {"source": "keys", "keys": [tc["key"]]}, expect=404)
    c.get(f"{p}/test-runs/{req['key']}/summary", expect=404)
    c.get(f"{p}/test-runs/{req['key']}/export.json", expect=404)
    assert c.get(f"{p}/test-runs/{req['key']}/export-junit", expect=404)["error"]["code"] == "not_found"


def test_selection_roles_and_frozen_run(team, project):
    c, v = team["contributor"], team["viewer"]
    p = f"/projects/{project}"
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    body = {"source": "keys", "keys": [tc["key"]]}
    v.post(f"{p}/test-runs/{run['key']}/selection?dry_run=false", body, expect=403)
    v.post(f"{p}/test-runs/{run['key']}/selection", body, expect=403)  # even the preview needs contributor
    sel(c, project, run, body)
    rec = recs(c, project, run)[0]
    v.post(f"{p}/test-runs/{run['key']}/records/remove", {"record_ids": [rec["id"]]}, expect=403)
    v.get(f"{p}/test-runs/{run['key']}/summary", expect=200)
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    patch(c, project, run, rec, {"result": "passed"})
    c.post(f"{p}/items/{run['key']}/transitions/complete", {})
    tc2 = tc_item(c, project, "T2")
    sel(c, project, run, {"source": "keys", "keys": [tc2["key"]]}, expect=423)
    c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [tc2["key"]]}, expect=423)
    c.post(f"{p}/test-runs/{run['key']}/records/remove", {"record_ids": [rec["id"]]}, expect=423)
    assert len(recs(c, project, run)) == 1


# --- selection: document --------------------------------------------------------------------------------------------


def test_document_live_order_reused_item_and_obsolete(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3 = world(c, project)
    other = new_item(c, project, "heading", "Second section", parent=spec["key"])
    c.post(f"{p}/links", {"type": "contains", "source": other["key"], "target": tc1["key"]})  # tc1 reused
    r.post(f"{p}/items/{tc3['key']}/transitions/mark_ready", {})
    r.post(f"{p}/items/{tc3['key']}/transitions/make_obsolete", {})
    run = mk_run(c, project)
    body = {"source": "document", "document": spec["key"]}
    res = sel(c, project, run, body, dry=True)
    assert keys(res) == [tc1["key"], tc2["key"], tc3["key"]]  # document order, the reused case once
    assert status_of(res)[tc3["key"]] == "obsolete_skipped" and res["counts"]["obsolete_skipped"] == 1
    assert res["document"] == {"key": spec["key"], "title": "Test spec"} and res["baseline"] is None
    applied = sel(c, project, run, body)
    assert applied["added"] == 2 and [x["test_case"] for x in applied["records"]] == [tc1["key"], tc2["key"]]
    assert all(x["source"] == "document" and not x["pinned"] and x["document"]["key"] == spec["key"]
               for x in applied["records"])
    again = sel(c, project, run, {**body, "include_obsolete": True})
    assert again["added"] == 1 and status_of(again)[tc1["key"]] == "already_in_run"
    assert [x["test_case"] for x in recs(c, project, run)] == [tc1["key"], tc2["key"], tc3["key"]]
    # a section works as a document as well; a requirement or test case is none
    sec = sel(c, project, mk_run(c, project, "R2"), {"source": "document", "document": other["key"]}, dry=True)
    assert keys(sec) == [tc1["key"]]
    sel(c, project, run, {"source": "document", "document": tc1["key"]}, expect=422)
    sel(c, project, run, {"source": "document"}, expect=422)
    sel(c, project, run, {"source": "document", "document": "SPEC-999"}, expect=404)


def test_only_released_skips_unreleased_cases(team, project):
    c, r = team["contributor"], team["reviewer"]
    spec, tc1, tc2, tc3 = world(c, project)
    r.post(f"/projects/{project}/items/{tc2['key']}/transitions/mark_ready", {})
    res = sel(c, project, mk_run(c, project), {"source": "document", "document": spec["key"], "only_released": True},
              dry=True)
    assert status_of(res) == {tc1["key"]: "unreleased_skipped", tc2["key"]: "new", tc3["key"]: "unreleased_skipped"}


def test_document_selection_applies_the_variant(team, project):
    c = team["contributor"]
    spec = new_item(c, project, "specification", "Spec")
    a = tc_item(c, project, "Only A", parent=spec["key"], applicability="FA")
    b = tc_item(c, project, "Only B", parent=spec["key"], applicability="FB")
    both = tc_item(c, project, "Both", parent=spec["key"])
    var = new_item(c, project, "variant", "Variant A", fields={"selection": ["FA"]})
    body = {"source": "document", "document": spec["key"]}
    assert keys(sel(c, project, mk_run(c, project), body, dry=True)) == [a["key"], b["key"], both["key"]]
    # the run's own variant filters the selection ...
    run = mk_run(c, project, "Run A", variant=var["key"])
    assert keys(sel(c, project, run, body, dry=True)) == [a["key"], both["key"]]
    # ... unless asked not to, and an explicit variant wins; an unknown one is refused
    assert keys(sel(c, project, run, {**body, "apply_variant": False}, dry=True)) == [a["key"], b["key"], both["key"]]
    assert keys(sel(c, project, mk_run(c, project), {**body, "variant": var["key"]}, dry=True)) == \
        [a["key"], both["key"]]
    sel(c, project, run, {**body, "variant": "VAR-99"}, dry=True, expect=404)


def _frozen_world(c, r, project):
    spec, tc1, tc2, tc3 = world(c, project)
    base = r.post(f"/projects/{project}/baselines", {"name": "PDR", "scope": spec["key"]}, expect=201)
    return spec, tc1, tc2, tc3, base


def test_document_on_baseline_is_frozen(team, project):
    c, r, m = team["contributor"], team["reviewer"], team["manager"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3, base = _frozen_world(c, r, project)
    # after the baseline: a case is edited, one is added, one is deleted
    c.patch(f"{p}/items/{tc1['key']}", {"title": "T1 changed", "fields": {"test_steps": [{"step": "only", "expected": "x"}]}})
    tc4 = tc_item(c, project, "T4 new", parent=spec["key"])
    m.delete(f"{p}/items/{tc3['key']}")
    run = mk_run(c, project)
    body = {"source": "document", "document": spec["key"], "baseline": base["id"]}
    res = sel(c, project, run, body, dry=True)
    assert keys(res) == [tc1["key"], tc2["key"], tc3["key"]] and tc4["key"] not in keys(res)
    assert status_of(res)[tc3["key"]] == "deleted_skipped" and res["counts"]["deleted_skipped"] == 1
    first = next(x for x in res["candidates"] if x["key"] == tc1["key"])
    assert first["version"] == "A.1" and first["current_version"] == "A.2" and first["version_no"] == 1
    assert res["baseline"]["name"] == "PDR" and res["baseline"]["revision_rule"] == "latest" and res["pinned"] is True
    out = sel(c, project, run, body)
    assert out["added"] == 2
    rows = by_case(out["records"])
    r1 = rows[tc1["key"]]
    assert r1["pinned"] and r1["source"] == "baseline" and r1["baseline"] == {"id": base["id"], "name": "PDR"}
    assert r1["document"]["key"] == spec["key"] and r1["tested_version_label"] == "A.1" and r1["outdated"] is True
    assert r1["follows_current"] is False and [s["step"] for s in r1["steps"]] == ["s1", "s2"]  # the old steps
    # deleted after the selection: still in the run, flagged, executable
    m.delete(f"{p}/items/{tc2['key']}")
    r2 = by_case(recs(c, project, run))[tc2["key"]]
    assert r2["deleted"] is True
    patch(c, project, run, r2, {"result": "passed"})


def test_released_baseline_holds_the_released_versions(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec = new_item(c, project, "specification", "Spec")
    tc1, tc2 = (tc_item(c, project, f"T{i}", parent=spec["key"]) for i in (1, 2))
    for tc in (tc1, tc2):
        r.post(f"{p}/items/{tc['key']}/transitions/mark_ready", {})
    c.post(f"{p}/items/{spec['key']}/transitions/freeze", {})
    approve(spec["key"], project, c, r, transition="release")
    r.post(f"{p}/items/{tc2['key']}/revise", {})  # a new revision is in work; the released one is A.1
    c.patch(f"{p}/items/{tc2['key']}", {"title": "T2 in work"})
    base = r.post(f"{p}/baselines", {"name": "Rel", "scope": spec["key"], "revision_rule": "released"}, expect=201)
    res = sel(c, project, mk_run(c, project), {"source": "document", "document": spec["key"], "baseline": base["id"]},
              dry=True)
    cand = {x["key"]: x for x in res["candidates"]}
    assert cand[tc2["key"]]["version"] == "A.1" and cand[tc2["key"]]["current_version"] == "B.2"
    # a specification that was not released is not part of a released baseline
    other, *_ = world(c, project)
    sel(c, project, mk_run(c, project, "R2"), {"source": "document", "document": other["key"],
                                                "baseline": base["id"]}, dry=True, expect=404)


def test_baseline_of_another_project_and_missing_baseline(team, project, admin):
    c = team["contributor"]
    spec, *_ = world(c, project)
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    other_spec = far(admin, "PY", "specification", "Foreign")
    foreign = admin.post("/projects/PY/baselines", {"name": "Foreign"}, expect=201)
    run = mk_run(c, project)
    sel(c, project, run, {"source": "document", "document": spec["key"], "baseline": foreign["id"]}, dry=True,
        expect=404)
    sel(c, project, run, {"source": "document", "document": spec["key"], "baseline": str(uuid.uuid4())}, dry=True,
        expect=404)
    sel(c, project, run, {"source": "document", "document": other_spec["key"]}, dry=True, expect=404)


def test_baselines_contains_filter(team, project, admin):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3 = world(c, project)
    other = new_item(c, project, "specification", "Other spec")
    scoped = r.post(f"{p}/baselines", {"name": "Spec only", "scope": spec["key"]}, expect=201)
    whole = r.post(f"{p}/baselines", {"name": "Everything"}, expect=201)
    scoped_other = r.post(f"{p}/baselines", {"name": "Other only", "scope": other["key"]}, expect=201)
    found = c.get(f"{p}/baselines?contains={spec['key']}")
    assert {b["id"]: b["scope_is_document"] for b in found} == {scoped["id"]: True, whole["id"]: False}
    assert [b["id"] for b in c.get(f"{p}/baselines?contains={other['key']}")] == [scoped_other["id"], whole["id"]]
    assert len(c.get(f"{p}/baselines")) == 3 and c.get(f"{p}/baselines")[0]["scope_is_document"] is False
    c.get(f"{p}/baselines?contains=SPEC-999", expect=404)
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    foreign = far(admin, "PY", "specification", "Foreign")
    c.get(f"{p}/baselines?contains={foreign['key']}", expect=404)  # another project's item is unknown here


# --- selection: query, preview, conflicts, provenance ---------------------------------------------------------------


def test_query_selection_include_and_truncation(team, project, monkeypatch):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    a = tc_item(c, project, "Alpha", fields={"test_level": "unit"})
    b = tc_item(c, project, "Beta", fields={"test_level": "system"})
    d = tc_item(c, project, "Gamma", fields={"test_level": "unit"})
    r.post(f"{p}/items/{d['key']}/transitions/mark_ready", {})
    new_item(c, project, "system_requirement", "A requirement named Alpha")
    run = mk_run(c, project)
    res = sel(c, project, run, {"source": "query", "query": {"ql": "field.test_level:unit"}}, dry=True)
    assert keys(res) == [a["key"], d["key"]] and res["source"] == "query"  # only test cases, whatever the query says
    assert keys(sel(c, project, run, {"source": "query", "query": {"state": ["ready"]}}, dry=True)) == [d["key"]]
    assert keys(sel(c, project, run, {"source": "query", "query": {"q": "Alpha"}}, dry=True)) == [a["key"]]
    assert keys(sel(c, project, run, {"source": "query", "query": {"type": ["system_requirement"]}},
                    dry=True)) == []  # a type that is no test case type selects nothing
    out = sel(c, project, run, {"source": "query", "query": {"ql": "field.test_level:unit"},
                                "include": [a["key"].lower()]})
    assert out["added"] == 1 and out["records"][0]["source"] == "query" and out["records"][0]["document"] is None
    sel(c, project, run, {"source": "query"}, dry=True, expect=422)
    sel(c, project, run, {"source": "query", "query": {"ql": "nosuchfield:1"}}, dry=True, expect=422)
    monkeypatch.setattr(selection, "MAX_QUERY", 2)
    big = sel(c, project, run, {"source": "query", "query": {}}, dry=True)
    assert big["truncated"] is True and keys(big) == [a["key"], b["key"]]


def test_dry_run_writes_nothing(team, project):
    c = team["contributor"]
    spec, tc1, *_ = world(c, project)
    run = mk_run(c, project)
    res = sel(c, project, run, {"source": "document", "document": spec["key"]}, dry=True)
    assert res["dry_run"] is True and res["added"] == 0 and res["counts"]["new"] == 3 and "records" not in res
    assert recs(c, project, run) == []
    history = c.get(f"/projects/{project}/items/{run['key']}/history")
    assert not any("test case" in h["summary"].lower() for h in history)
    # the default of the endpoint is the preview
    res = c.post(f"/projects/{project}/test-runs/{run['key']}/selection", {"source": "keys", "keys": [tc1["key"]]})
    assert res["dry_run"] is True and recs(c, project, run) == []


def test_version_conflict_and_already_in_run_are_reported(team, project):
    c = team["contributor"]
    spec, tc1, tc2, tc3 = world(c, project)
    run = mk_run(c, project)
    body = {"source": "keys", "keys": [tc1["key"], tc2["key"]]}
    sel(c, project, run, {**body, "pin": True})
    c.patch(f"/projects/{project}/items/{tc1['key']}", {"title": "T1 v2"})
    res = sel(c, project, run, {"source": "keys", "keys": [tc1["key"], tc2["key"], tc3["key"]], "pin": True})
    assert status_of(res) == {tc1["key"]: "version_conflict", tc2["key"]: "already_in_run", tc3["key"]: "new"}
    conflict = next(x for x in res["candidates"] if x["key"] == tc1["key"])
    assert conflict["version_no"] == 2 and conflict["record_version_no"] == 1 and res["added"] == 1
    kept = by_case(recs(c, project, run))[tc1["key"]]
    assert kept["tested_version_no"] == 1 and kept["pinned"] is True  # the record is untouched


def test_mixed_sources_provenance_and_audit(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3 = world(c, project)
    extra = tc_item(c, project, "Extra")
    run = mk_run(c, project)
    sel(c, project, run, {"source": "document", "document": spec["key"], "include": [tc1["key"], tc2["key"]]})
    sel(c, project, run, {"source": "keys", "keys": [extra["key"]], "pin": True})
    rows = by_case(recs(c, project, run))
    assert (rows[tc1["key"]]["source"], rows[tc1["key"]]["pinned"]) == ("document", False)
    assert (rows[extra["key"]]["source"], rows[extra["key"]]["pinned"]) == ("manual", True)
    assert rows[extra["key"]]["document"] is None and rows[extra["key"]]["baseline"] is None
    summary = c.get(f"{p}/test-runs/{run['key']}/summary")
    groups = {(s["source"], s["pinned"]): s["count"] for s in summary["sources"]}
    assert groups == {("document", False): 2, ("manual", True): 1}
    history = c.get(f"{p}/items/{run['key']}/history")
    assert sum(1 for h in history if h["summary"].startswith("Added ")) == 2


def test_concurrent_add_ends_as_409_not_500(team, project, monkeypatch):
    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    # the read that would show the record is stale: the second writer runs into the unique constraint
    monkeypatch.setattr(selection, "_existing_records", lambda db, r: {})
    out = sel(c, project, run, {"source": "keys", "keys": [tc["key"]]}, expect=409)
    assert out["error"]["code"] == "conflict" and len(recs(c, project, run)) == 1


def test_run_size_cap_and_positions(team, project, monkeypatch):
    c = team["contributor"]
    spec, tc1, tc2, tc3 = world(c, project)
    extra = tc_item(c, project, "Extra")  # lower item sequence than none: added by hand, no position
    run = mk_run(c, project)
    sel(c, project, run, {"source": "keys", "keys": [extra["key"]]})
    sel(c, project, run, {"source": "document", "document": spec["key"]})
    rows = recs(c, project, run)
    assert [r["test_case"] for r in rows] == [tc1["key"], tc2["key"], tc3["key"], extra["key"]]  # positions first
    assert [r["position"] for r in rows] == [1, 2, 3, None]
    monkeypatch.setattr(selection, "MAX_RECORDS", 5)
    more = [tc_item(c, project, f"M{i}") for i in range(2)]
    err = sel(c, project, run, {"source": "keys", "keys": [m["key"] for m in more]}, expect=422)
    assert "at most 5" in err["error"]["message"] and len(recs(c, project, run)) == 4


def test_new_record_invariant(team, project, db):
    from almlight.modules.verification import service

    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    run_row = db.execute(select(Item).where(Item.key == run["key"])).scalar_one()
    tc_row = db.execute(select(Item).where(Item.key == tc["key"])).scalar_one()
    with pytest.raises(ValueError):
        service.new_record(run_row, tc_row, source="baseline", pinned=True)  # no baseline named
    with pytest.raises(ValueError):
        service.new_record(run_row, tc_row, source="baseline", baseline_id=uuid.uuid4(), pinned=False)
    with pytest.raises(ValueError):
        service.new_record(run_row, tc_row, source="unknown")
    rec = service.new_record(run_row, tc_row, source="import")
    assert (rec.pinned, rec.position, rec.test_case_version_no) == (False, None, tc_row.version_no)


def test_nothing_of_another_project_can_be_selected(team, project, admin, db):
    c = team["contributor"]
    p = f"/projects/{project}"
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    spec_y = far(admin, "PY", "specification", "Foreign spec")
    tc_y = far(admin, "PY", "test_case", "Foreign case", parent=spec_y["key"])
    run = mk_run(c, project)
    for body in ({"source": "keys", "keys": [tc_y["key"]]}, {"source": "keys", "keys": [tc_y["id"]]},
                 {"source": "document", "document": spec_y["key"]}, {"source": "document", "document": spec_y["id"]}):
        c.post(f"{p}/test-runs/{run['key']}/selection?dry_run=false", body, expect=404)
    # a key that is not in the candidates cannot be smuggled in through "include"
    own = tc_item(c, project, "Own")
    res = sel(c, project, run, {"source": "keys", "keys": [own["key"]], "include": [tc_y["key"]]})
    assert res["added"] == 0
    assert keys(sel(c, project, run, {"source": "query", "query": {"q": "Foreign"}}, dry=True)) == []
    assert recs(c, project, run) == [] and db.execute(select(Record)).first() is None


# --- execution: pinning, partial updates, removal -------------------------------------------------------------------


def _baseline_run(c, r, project, **fields):
    """Run frozen on a baseline of the standard world, after tc1 got a one-step version."""
    spec, tc1, tc2, tc3, base = _frozen_world(c, r, project)
    c.patch(f"/projects/{project}/items/{tc1['key']}", {"fields": {"test_steps": [{"step": "only", "expected": "x"}]}})
    run = mk_run(c, project, **fields)
    sel(c, project, run, {"source": "document", "document": spec["key"], "baseline": base["id"]})
    return spec, tc1, tc2, tc3, run


def test_pinned_record_executes_the_pinned_version(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3, run = _baseline_run(c, r, project)
    rec = by_case(recs(c, project, run))[tc1["key"]]
    assert len(rec["steps"]) == 2 and rec["tested_version_label"] == "A.1"  # the head has one step now
    out = patch(c, project, run, rec, {"step_results": [{"result": "passed", "actual": "a"}, {"result": "failed"}]})
    done = by_case(out)[tc1["key"]]
    assert done["result"] == "failed" and len(done["step_results"]) == 2  # validated against the pinned steps
    assert done["tested_version_no"] == 1 and done["tested_version_label"] == "A.1" and done["outdated"] is True
    c.patch(f"{p}/items/{tc1['key']}", {"title": "T1 once more"})  # the head moves on; the record does not
    again = by_case(patch(c, project, run, rec, {"comment": "seen"}))[tc1["key"]]
    assert again["tested_version_no"] == 1 and again["pinned"] is True and again["current_version"] == "A.3"
    patch(c, project, run, rec, {"step_results": [{"result": "passed"}, {"result": "passed"}, {"result": "passed"}]})
    assert len(by_case(recs(c, project, run))[tc1["key"]]["step_results"]) == 2  # never longer than its own steps


def test_unpinned_record_follows_the_head_until_its_first_result(team, project):
    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    assert rec["follows_current"] is True and rec["outdated"] is False and rec["pinned"] is False
    c.patch(f"/projects/{project}/items/{tc['key']}", {"fields": {"test_steps": [{"step": "new", "expected": "n"}]}})
    rec = recs(c, project, run)[0]
    assert rec["outdated"] is False and rec["tested_version_no"] == 2 and rec["steps"][0]["step"] == "new"
    out = patch(c, project, run, rec, {"step_results": [{"result": "passed"}]})[0]  # the first result fixes version 2
    assert out["tested_version_label"] == "A.2" and out["follows_current"] is False and out["outdated"] is False
    c.patch(f"/projects/{project}/items/{tc['key']}", {"fields": {"test_steps": STEPS + STEPS}})  # 4 steps now
    out = recs(c, project, run)[0]
    assert out["outdated"] is True and out["tested_version_label"] == "A.2" and len(out["steps"]) == 1
    # step results are validated against the executed version (1 step), not the head (4 steps)
    out = patch(c, project, run, rec, {"step_results": [{"result": "failed"}] * 4})[0]
    assert len(out["step_results"]) == 1 and out["result"] == "failed" and out["tested_version_no"] == 2
    # a reset of the result alone keeps the step results: they are evidence, the record stays on its version
    out = patch(c, project, run, rec, {"result": "not_run"})[0]
    assert out["result"] == "not_run" and len(out["step_results"]) == 1 and out["follows_current"] is False
    assert out["outdated"] is True and out["tested_version_no"] == 2
    # clearing them as well (an explicit empty list) makes the record follow the head again; the next result takes
    # the version of that time
    out = patch(c, project, run, rec, {"result": "not_run", "step_results": []})[0]
    assert out["step_results"] == [] and out["follows_current"] is True and out["outdated"] is False
    assert out["tested_version_no"] == 3
    assert len(out["steps"]) == 4
    out = patch(c, project, run, rec, {"result": "passed"})[0]
    assert out["tested_version_label"] == "A.3" and out["executed_at"]


def test_patch_changes_only_what_it_is_given(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    patch(c, project, run, rec, {"result": "failed", "duration_ms": 1500, "comment": "first"})
    made = c.post(f"{p}/test-runs/{run['key']}/records/{rec['id']}/defect", {"step": 2}, expect=201)
    row = made["records"][0]
    assert row["defect"] == made["defect"] and row["duration_ms"] == 1500
    # what the UI sends (result + comment) used to unlink the defect and wipe the duration
    row = patch(c, project, run, rec, {"result": "failed", "comment": "second"})[0]
    assert (row["defect"], row["duration_ms"], row["comment"]) == (made["defect"], 1500, "second")
    row = patch(c, project, run, rec, {"duration_ms": 900})[0]
    assert (row["result"], row["comment"], row["duration_ms"]) == ("failed", "second", 900)
    row = patch(c, project, run, rec, {})[0]  # an empty body changes nothing
    assert (row["result"], row["defect"], row["duration_ms"]) == ("failed", made["defect"], 900)
    row = patch(c, project, run, rec, {"defect": None, "comment": None})[0]  # null clears explicitly
    assert row["defect"] is None and row["comment"] is None and row["duration_ms"] == 900
    row = patch(c, project, run, rec, {"defect": made["defect"]})[0]
    assert row["defect"] == made["defect"]
    patch(c, project, run, rec, {"defect": "PR-999"}, expect=404)
    patch(c, project, run, rec, {"result": "auto"}, expect=422)  # nothing to derive it from
    patch(c, project, run, rec, {"result": "great"}, expect=422)


def test_defect_quotes_the_pinned_steps(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3, run = _baseline_run(c, r, project)
    rec = by_case(recs(c, project, run))[tc1["key"]]
    patch(c, project, run, rec, {"step_results": [{"result": "failed", "actual": "boom"}, {"result": "not_run"}]})
    made = c.post(f"{p}/test-runs/{run['key']}/records/{rec['id']}/defect", {"step": 1}, expect=201)
    text_ = c.get(f"{p}/items/{made['defect']}")["description"]
    assert "s1" in text_ and "only" not in text_ and "A.1" in text_ and "boom" in text_


def test_remove_refuses_records_with_results(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run = mk_run(c, project)
    cases = [tc_item(c, project, f"T{i}") for i in range(4)]
    sel(c, project, run, {"source": "keys", "keys": [t["key"] for t in cases]})
    rows = by_case(recs(c, project, run))
    plain, done, steps, failed = (rows[t["key"]] for t in cases)
    patch(c, project, run, done, {"result": "passed"})
    patch(c, project, run, steps, {"step_results": [{"result": "not_run", "actual": "noted"}, {}]})
    patch(c, project, run, failed, {"result": "failed"})
    c.post(f"{p}/test-runs/{run['key']}/records/{failed['id']}/defect", {}, expect=201)
    ghost = str(uuid.uuid4())
    out = c.post(f"{p}/test-runs/{run['key']}/records/remove",
                 {"record_ids": [plain["id"], done["id"], steps["id"], failed["id"], ghost, plain["id"]]})
    assert out["removed"] == 1
    assert {x["id"]: x["reason"] for x in out["refused"]} == {done["id"]: "has_result", steps["id"]: "has_result",
                                                             failed["id"]: "has_result", ghost: "not_found"}
    assert len(out["records"]) == 3
    patch(c, project, run, done, {"result": "not_run"})  # reset: the evidence is gone, the record may go
    again = c.post(f"{p}/test-runs/{run['key']}/records/remove", {"record_ids": [done["id"]]})
    assert again["removed"] == 1 and again["refused"] == []
    history = c.get(f"{p}/items/{run['key']}/history")
    assert sum(1 for h in history if h["summary"].startswith("Removed ")) == 2
    # a record of another run is not found, never removed
    other = mk_run(c, project, "Other")
    sel(c, project, other, {"source": "keys", "keys": [cases[0]["key"]]})
    foreign = recs(c, project, other)[0]
    res = c.post(f"{p}/test-runs/{run['key']}/records/remove", {"record_ids": [foreign["id"]]})
    assert res["removed"] == 0 and res["refused"][0]["reason"] == "not_found" and len(recs(c, project, other)) == 1
    c.post(f"{p}/test-runs/{run['key']}/records/remove", {"record_ids": ["nope"]}, expect=422)


# --- verification status ---------------------------------------------------------------------------------------------


def _verified(c, project):
    req = new_item(c, project, "system_requirement", "Req")
    tc = tc_item(c, project, "Verifier")
    c.post(f"/projects/{project}/links", {"type": "verifies", "source": tc["key"], "target": req["key"]})
    return req, tc


def test_status_prefers_the_result_on_the_current_version(team, project, db):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec = new_item(c, project, "specification", "S")
    tc = tc_item(c, project, "Verifier", parent=spec["key"])
    req = new_item(c, project, "system_requirement", "Req")
    c.post(f"{p}/links", {"type": "verifies", "source": tc["key"], "target": req["key"]})
    base = r.post(f"{p}/baselines", {"name": "PDR", "scope": spec["key"]}, expect=201)  # tc at A.1
    c.patch(f"{p}/items/{tc['key']}", {"title": "Verifier v2"})
    run_new = mk_run(c, project, "Current")
    sel(c, project, run_new, {"source": "keys", "keys": [tc["key"]]})
    patch(c, project, run_new, recs(c, project, run_new)[0], {"result": "failed"})
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "failed"
    # a later run, frozen on the old version, passes: it must not hide the newer failure
    run_old = mk_run(c, project, "Frozen")
    sel(c, project, run_old, {"source": "document", "document": spec["key"], "baseline": base["id"]})
    old_rec = recs(c, project, run_old)[0]
    assert old_rec["tested_version_no"] == 1
    patch(c, project, run_old, old_rec, {"result": "passed"})
    status = c.get(f"{p}/items/{req['key']}/verification")
    assert status["status"] == "failed" and status["tests"][0]["result"] == "failed"
    assert c.get(f"{p}/coverage?type=system_requirement")["verified_pct"] == 0
    kpi = c.get(f"{p}/kpis/retest-effort")["overall"]
    assert kpi["failed"] == 1 and kpi["passed_current"] == 0


def test_only_an_old_version_result_reads_as_retest(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec = new_item(c, project, "specification", "S")
    tc = tc_item(c, project, "Verifier", parent=spec["key"])
    req = new_item(c, project, "system_requirement", "Req")
    c.post(f"{p}/links", {"type": "verifies", "source": tc["key"], "target": req["key"]})
    base = r.post(f"{p}/baselines", {"name": "PDR", "scope": spec["key"]}, expect=201)
    c.patch(f"{p}/items/{tc['key']}", {"title": "Verifier v2"})
    run = mk_run(c, project)
    sel(c, project, run, {"source": "document", "document": spec["key"], "baseline": base["id"]})
    patch(c, project, run, recs(c, project, run)[0], {"result": "passed"})
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "retest"
    assert c.get(f"{p}/kpis/retest-effort")["overall"]["needs_retest"] == 1
    m = team["manager"]
    m.delete(f"{p}/items/{tc['key']}")  # a deleted case verifies nothing any more
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "none"


def _foreign_record(db, run_ref, tc_ref, result="passed"):
    from almlight.modules.projects.models import Project

    def item(ref):
        return db.execute(select(Item).join(Project, Project.id == Item.project_id)
                          .where(Project.key == ref[0], Item.key == ref[1])).scalar_one()

    run, tc = item(run_ref), item(tc_ref)
    db.add(Record(run_id=run.id, test_case_id=tc.id, test_case_version_no=tc.version_no,
                      test_case_revision=tc.revision, result=result, executed_at=datetime.now(UTC)))
    db.commit()


def test_records_of_another_projects_run_never_count(team, project, admin, db):
    c = team["contributor"]
    p = f"/projects/{project}"
    req, tc = _verified(c, project)
    never = tc_item(c, project, "Never run")
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    run_y = new_item(admin, "PY", "test_run", "Foreign run")
    # the API refuses it; a bad import or a manual fix could still leave such a row
    _foreign_record(db, ("PY", run_y["key"]), (project, tc["key"]), "passed")
    _foreign_record(db, ("PY", run_y["key"]), (project, never["key"]), "passed")
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "not_run"
    cov = c.get(f"{p}/coverage?type=system_requirement")
    assert cov["verified_pct"] == 0 and cov["rows"][0]["verification"] == "not_run"
    kpi = c.get(f"{p}/kpis/retest-effort")["overall"]
    assert kpi["never_run"] == 2 and kpi["passed_current"] == 0
    c.get(f"{p}/maturity")  # reads the same status; must not raise
    # and the same case in a run of its own project counts
    run = mk_run(c, project)
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    patch(c, project, run, recs(c, project, run)[0], {"result": "passed"})
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "passed"
    assert c.get(f"{p}/kpis/retest-effort")["overall"]["passed_current"] == 1


def test_records_of_another_project_do_not_change_the_functional_views(admin, make_user, db):
    from test_functional import Product, chain_world

    s = Product(admin, make_user)
    w = chain_world(s)
    nodes = lambda v: {n["key"]: n["status"] for n in next(c for c in v["columns"] if c["id"] == "tests")["nodes"]}  # noqa: E731
    before = nodes(s.chain(w.chain))
    assert before == {w.tc1: "passed", w.tc2: "failed"}
    admin.post("/projects", {"key": "RT", "name": "Other", "template": "function_oriented"})
    run_y = new_item(admin, "RT", "test_run", "Foreign run")
    _foreign_record(db, ("RT", run_y["key"]), (s.key, w.tc1), "failed")
    _foreign_record(db, ("RT", run_y["key"]), (s.key, w.tc2), "passed")
    assert nodes(s.chain(w.chain)) == before


# --- metrics ---------------------------------------------------------------------------------------------------------


def metrics_world(c, project):
    """Six cases in one run: 2 passed (1 s, 3 s), 1 failed (2 s, defect), 1 blocked, 1 skipped, 1 not run."""
    p = f"/projects/{project}"
    reqs = [new_item(c, project, "system_requirement", f"Req {i}") for i in (1, 2, 3)]
    tcs = [tc_item(c, project, f"Case {i}") for i in range(1, 7)]
    for tc, req in ((tcs[0], reqs[0]), (tcs[1], reqs[0]), (tcs[2], reqs[1]), (tcs[4], reqs[2])):
        c.post(f"{p}/links", {"type": "verifies", "source": tc["key"], "target": req["key"]})
    run = mk_run(c, project, "Lab run", build="1.4.2", environment="HIL", run_kind="regression",
                 parameters=[{"key": "OS", "value": "Linux"}])
    sel(c, project, run, {"source": "keys", "keys": [t["key"] for t in tcs]})
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    rows = by_case(recs(c, project, run))
    for tc, body in ((tcs[0], {"result": "passed", "duration_ms": 1000}),
                     (tcs[1], {"result": "failed", "duration_ms": 2000, "comment": "=HYPERLINK(\"http://x\",\"y\")"}),
                     (tcs[2], {"result": "blocked"}), (tcs[3], {"result": "skipped"}),
                     (tcs[4], {"result": "passed", "duration_ms": 3000})):
        patch(c, project, run, rows[tc["key"]], body)
    defect = c.post(f"{p}/test-runs/{run['key']}/records/{rows[tcs[1]['key']]['id']}/defect", {"step": 1},
                    expect=201)["defect"]
    c.patch(f"{p}/items/{tcs[4]['key']}", {"title": "Case 5 edited"})  # executed on A.1, head A.2 now
    return run, tcs, reqs, defect


def test_run_summary_numbers(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run, tcs, reqs, defect = metrics_world(c, project)
    s = c.get(f"{p}/test-runs/{run['key']}/summary")
    assert s["run"]["key"] == run["key"] and s["run"]["state"] == "in_progress" and s["run"]["frozen"] is False
    assert (s["run"]["run_kind"], s["run"]["build"], s["run"]["environment"]) == ("regression", "1.4.2", "HIL")
    assert s["run"]["parameters"] == [{"key": "OS", "value": "Linux"}] and s["run"]["template"] is None
    assert s["progress"] == {"total": 6, "executed": 5, "pct": 83}
    assert s["results"] == {"not_run": 1, "passed": 2, "failed": 1, "blocked": 1, "skipped": 1}
    assert s["pass_rate_pct"] == 50 and s["passed_of_total_pct"] == 33  # skipped carries no verdict
    assert (s["failed"], s["blocked"]) == (1, 1)
    assert s["defects"]["count"] == 1 and s["defects"]["open_count"] == 1
    d = s["defects"]["items"][0]
    assert d["key"] == defect and d["open"] is True and d["records"] == [tcs[1]["key"]]
    assert (s["outdated"], s["outdated_pinned"], s["pinned"], s["deleted_cases"]) == (1, 0, 0, 0)
    assert s["time"]["total_ms"] == 6000 and s["time"]["avg_ms"] == 2000 and s["time"]["unknown"] == 2
    assert s["time"]["started_at"] and s["time"]["finished_at"] is None and s["time"]["wall_ms"] is not None
    assert len(s["testers"]) == 1 and s["testers"][0]["user"]["username"] == "carla"
    assert {k: s["testers"][0][k] for k in ("executed", "passed", "failed", "blocked", "skipped", "duration_ms")} == \
        {"executed": 5, "passed": 2, "failed": 1, "blocked": 1, "skipped": 1, "duration_ms": 6000}
    assert s["sources"] == [{"source": "manual", "document": None, "origin": None, "baseline": None, "count": 6,
                             "pinned": False}]  # "origin" is the earlier run of a record taken from a run (ADR-0042)
    cov = s["coverage"]
    assert cov["targets"] == 3 and cov["run_status"] == {"passed": 1, "failed": 2, "not_run": 0}
    assert cov["overall"] == {"passed": 0, "retest": 1, "failed": 2, "not_run": 0}
    assert cov["cases_without_verifies"] == 2
    rows = {r["key"]: r for r in cov["rows"]}
    assert (rows[reqs[0]["key"]]["run_status"], rows[reqs[0]["key"]]["overall"]) == ("failed", "failed")
    assert (rows[reqs[2]["key"]]["run_status"], rows[reqs[2]["key"]]["overall"]) == ("passed", "retest")
    assert rows[reqs[0]["key"]]["cases"] == [tcs[0]["key"], tcs[1]["key"]]
    # the defect is closed: no longer open
    c.post(f"{p}/items/{defect}/transitions/analyse", {})
    c.post(f"{p}/items/{defect}/transitions/resolve", {"comment": "fixed"})
    s = c.get(f"{p}/test-runs/{run['key']}/summary")
    assert (s["defects"]["count"], s["defects"]["open_count"]) == (1, 0) and s["defects"]["items"][0]["open"] is False
    # a finished run reports when it was finished
    for rec in recs(c, project, run):
        if rec["result"] == "not_run":
            patch(c, project, run, rec, {"result": "passed"})
    c.post(f"{p}/items/{run['key']}/transitions/complete", {})
    done = c.get(f"{p}/test-runs/{run['key']}/summary")
    assert done["run"]["frozen"] is True and done["time"]["finished_at"] and done["progress"]["pct"] == 100


def test_run_summary_of_an_empty_run_and_scoping(team, project, admin, anon):
    c, v = team["contributor"], team["viewer"]
    p = f"/projects/{project}"
    run = mk_run(c, project)
    s = v.get(f"{p}/test-runs/{run['key']}/summary")  # a viewer may read it
    assert s["progress"] == {"total": 0, "executed": 0, "pct": 0} and s["pass_rate_pct"] is None
    assert s["passed_of_total_pct"] == 0 and s["time"]["avg_ms"] is None and s["testers"] == [] and s["sources"] == []
    assert s["defects"] == {"count": 0, "open_count": 0, "items": []}
    assert s["coverage"]["targets"] == 0 and s["coverage"]["rows"] == []
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    admin.get(f"/projects/PY/test-runs/{run['key']}/summary", expect=404)  # a run of project PX, asked via PY
    admin.get(f"/projects/PY/test-runs/{run['key']}/records", expect=404)
    anon.get(f"{p}/test-runs/{run['key']}/summary", expect=401)


def test_runs_list_with_progress_and_filters(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run, tcs, *_ = metrics_world(c, project)
    empty = mk_run(c, project, "Empty planned", variant="VAR-1")
    page = c.get(f"{p}/test-runs")
    assert page["total"] == 2 and {r["key"] for r in page["items"]} == {run["key"], empty["key"]}
    row = next(r for r in page["items"] if r["key"] == run["key"])
    assert (row["total"], row["executed"], row["passed"], row["failed"], row["blocked"], row["pct"]) == (6, 5, 2, 1, 1, 83)
    assert (row["run_kind"], row["build"], row["state"], row["template"]) == ("regression", "1.4.2", "in_progress", None)
    assert next(r for r in page["items"] if r["key"] == empty["key"])["pct"] == 0
    assert [r["key"] for r in c.get(f"{p}/test-runs?state=planned")["items"]] == [empty["key"]]
    assert [r["key"] for r in c.get(f"{p}/test-runs?q=Lab")["items"]] == [run["key"]]
    assert [r["key"] for r in c.get(f"{p}/test-runs?variant=VAR-1")["items"]] == [empty["key"]]
    assert c.get(f"{p}/test-runs?limit=1&offset=1")["total"] == 2
    c.get(f"{p}/test-runs?limit=0", expect=422)
    c.get(f"{p}/test-runs?template=TRT-1", expect=200)  # a template filter with nothing behind it is just empty
    new_item(c, project, "system_requirement", "not a run")
    assert c.get(f"{p}/test-runs")["total"] == 2


# --- exports ---------------------------------------------------------------------------------------------------------


def test_export_xlsx_sheets_and_formula_safety(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run, tcs, *_ = metrics_world(c, project)
    res = c.get(f"{p}/test-runs/{run['key']}/export.xlsx")
    assert res.headers["content-disposition"] == f'attachment; filename="{run["key"]}-results.xlsx"'
    assert res.headers["content-type"].startswith("application/vnd.openxmlformats")
    wb = load_workbook(io.BytesIO(res.content))
    assert wb.sheetnames == ["Summary", "Records", "Steps", "Requirements", "Defects", "_ariadne"]
    records = list(wb["Records"].iter_rows(values_only=True))
    assert list(records[0]) == ["#", "test_case", "title", "type", "test_level", "source", "specification", "baseline",
                                "pinned", "tested_version", "current_version", "outdated", "result", "comment",
                                "duration_s", "executed_by", "executed_at", "defect", "verifies", "source_run"]
    assert len(records) == 7
    row = dict(zip(records[0], records[2], strict=True))
    assert (row["test_case"], row["result"], row["duration_s"], row["executed_by"]) == (tcs[1]["key"], "failed", 2.0,
                                                                                          "carla")
    assert row["comment"] == "'=HYPERLINK(\"http://x\",\"y\")" and row["defect"].startswith("PR-")
    assert all(cell.data_type != "f" for ws in wb for r in ws.iter_rows() for cell in r)  # nothing is a formula
    outdated = dict(zip(records[0], records[5], strict=True))
    assert outdated["outdated"] in (True, "True") and outdated["tested_version"] == "A.1" \
        and outdated["current_version"] == "A.2"
    summary = {a: b for a, b in wb["Summary"].iter_rows(values_only=True)}
    assert summary["Test run"] == run["key"] and summary["Pass rate (%)"] == 50 and summary["Parameter OS"] == "Linux"
    assert len(list(wb["Steps"].iter_rows())) == 1 + 6 * 2
    assert [r[0] for r in wb["Requirements"].iter_rows(values_only=True)][0] == "requirement"
    assert len(list(wb["Defects"].iter_rows())) == 2
    # without steps there is no Steps sheet
    wb2 = load_workbook(io.BytesIO(c.get(f"{p}/test-runs/{run['key']}/export.xlsx?steps=false").content))
    assert wb2.sheetnames == ["Summary", "Records", "Requirements", "Defects", "_ariadne"]


def test_export_neutralises_every_formula_prefix_and_control_characters(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run = mk_run(c, project, "@SUM(1) run")
    tcs = [tc_item(c, project, t) for t in ("=1+1", "+cmd", "-2", "Tab", "Five")]
    sel(c, project, run, {"source": "keys", "keys": [t["key"] for t in tcs]})
    rows = recs(c, project, run)
    for rec, comment in zip(rows, ["=A1", "@B2", "-3", "\tTabbed", "bell\x07 and \x00 nul"], strict=True):
        patch(c, project, run, rec, {"result": "passed", "comment": comment})
    wb = load_workbook(io.BytesIO(c.get(f"{p}/test-runs/{run['key']}/export.xlsx").content))
    cells = [cell for ws in wb for r in ws.iter_rows() for cell in r if isinstance(cell.value, str)]
    assert all(cell.data_type != "f" and not cell.value.startswith(("=", "+", "-", "@", "\t", "\r")) for cell in cells)
    comments = [r[13] for r in wb["Records"].iter_rows(min_row=2, values_only=True)]
    assert comments == ["'=A1", "'@B2", "'-3", "'\tTabbed", "bell and  nul"]
    titles = [r[2] for r in wb["Records"].iter_rows(min_row=2, values_only=True)]
    assert titles == ["'=1+1", "'+cmd", "'-2", "Tab", "Five"]
    assert wb["Summary"]["B4"].value == "'@SUM(1) run"
    import csv

    text_ = c.get(f"{p}/test-runs/{run['key']}/export.csv").content.decode("utf-8-sig")
    table = list(csv.reader(io.StringIO(text_)))
    assert [r[13] for r in table[1:]] == ["'=A1", "'@B2", "'-3", "'\tTabbed", "bell and  nul"]


def test_export_csv_and_json(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run, tcs, reqs, defect = metrics_world(c, project)
    res = c.get(f"{p}/test-runs/{run['key']}/export.csv")
    assert res.content.startswith(b"\xef\xbb\xbf") and res.headers["content-type"].startswith("text/csv")
    assert res.headers["content-disposition"] == f'attachment; filename="{run["key"]}-results.csv"'
    import csv

    table = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
    assert table[0][:3] == ["#", "test_case", "title"] and len(table) == 7
    assert table[2][13] == "'=HYPERLINK(\"http://x\",\"y\")" and table[1][8] == "false" and table[5][11] == "true"
    res = raw(c, f"{p}/test-runs/{run['key']}/export.json")
    assert res.headers["content-disposition"] == f'attachment; filename="{run["key"]}-results.json"'
    data = json.loads(res.content)
    assert data["format"] == "ariadne-test-run/1" and data["project"]["key"] == project
    assert data["run"]["key"] == run["key"] and data["summary"]["progress"]["executed"] == 5
    assert len(data["records"]) == 6 and len(data["records"][0]["steps"]) == 2
    assert data["records"][1]["steps"][0] == {"step": 1, "action": "s1", "expected": "e1", "result": "not_run",
                                              "actual": "", "comment": ""}
    assert data["records"][1]["comment"] == "=HYPERLINK(\"http://x\",\"y\")"  # JSON keeps the text as it is
    assert data["records"][1]["verifies"] == [reqs[0]["key"]] and data["records"][1]["defect"] == defect
    assert data["defects"][0]["defect"] == defect and len(data["requirements"]) == 3
    assert datetime.fromisoformat(data["exported_at"]).tzinfo is not None
    lean = c.get(f"{p}/test-runs/{run['key']}/export.json?steps=false")
    assert all("steps" not in r for r in lean["records"])


def test_export_permissions_and_missing_runs(team, project, anon, admin):
    c, v = team["contributor"], team["viewer"]
    p = f"/projects/{project}"
    run, *_ = metrics_world(c, project)
    for fmt in ("xlsx", "csv", "json"):
        assert raw(v, f"{p}/test-runs/{run['key']}/export.{fmt}").status_code == 200  # read-only roles may export
        assert raw(anon, f"{p}/test-runs/{run['key']}/export.{fmt}").status_code == 401
        assert raw(c, f"{p}/test-runs/TR-999/export.{fmt}").status_code == 404
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    admin.get(f"/projects/PY/test-runs/{run['key']}/export.xlsx", expect=404)


def test_export_of_a_baseline_run_shows_the_pinned_version(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3, run = _baseline_run(c, r, project)
    data = c.get(f"{p}/test-runs/{run['key']}/export.json")
    first = data["records"][0]
    assert first["test_case"] == tc1["key"] and first["pinned"] is True and first["source"] == "baseline"
    assert (first["tested_version"], first["current_version"], first["outdated"]) == ("A.1", "A.2", True)
    assert first["baseline"] == "PDR" and first["specification"] == spec["key"] and len(first["steps"]) == 2
    assert data["summary"]["sources"][0]["baseline"]["name"] == "PDR" and data["summary"]["pinned"] == 3
    wb = load_workbook(io.BytesIO(c.get(f"{p}/test-runs/{run['key']}/export.xlsx").content))
    rows = list(wb["Records"].iter_rows(min_row=2, values_only=True))
    assert rows[0][8] in (True, "True") and rows[0][7] == "PDR" and rows[0][9] == "A.1"


# --- JUnit -------------------------------------------------------------------------------------------------------------

JUNIT = b"""<?xml version="1.0"?><testsuites><testsuite name="s">
<testcase classname="a.b" name="test_one" time="0.5"/>
<testcase classname="a.b" name="test_two" time="0.25"><failure message="=boom"/></testcase>
</testsuite></testsuites>"""


def test_junit_import_stays_consistent_with_summary_and_exports(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    one = tc_item(c, project, "One", fields={"automation_id": "a.b.test_one"})
    tc_item(c, project, "Two", fields={"automation_id": "a.b.test_two"})
    res = c.post(f"{p}/test-runs/import-junit", files={"file": ("r.xml", io.BytesIO(JUNIT), "text/xml")})
    run = res["run"]
    rows = c.get(f"{p}/test-runs/{run}/records")
    assert [r["source"] for r in rows] == ["import", "import"] and not any(r["pinned"] or r["baseline"] for r in rows)
    assert all(r["position"] is None and r["follows_current"] is False for r in rows)  # they have a result
    s = c.get(f"{p}/test-runs/{run}/summary")
    assert s["results"]["passed"] == 1 and s["results"]["failed"] == 1 and s["run"]["state"] == "completed"
    assert s["sources"][0]["source"] == "import" and s["sources"][0]["count"] == 2
    data = c.get(f"{p}/test-runs/{run}/export.json")
    assert [r["test_case"] for r in data["records"]] == [r["test_case"] for r in rows] and data["records"][0]["test_case"] == one["key"]
    junit = ET_root(c.get(f"{p}/test-runs/{run}/export-junit").content)
    assert [tc.get("name") for tc in junit.iter("testcase")] == ["test_one", "test_two"]
    assert [pr.get("name") for pr in junit.iter("property")] == ["run"]  # no parameters: no extra property


def ET_root(xml):  # noqa: N802
    from xml.etree import ElementTree as ET

    return ET.fromstring(xml)


# --- run-level parameters (keyvalue) -----------------------------------------------------------------------------------


def test_keyvalue_field_validation(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"

    def make(value, expect=201):
        return c.post(f"{p}/items", {"type": "test_run", "title": "R", "fields": {"parameters": value}}, expect=expect)

    ok = make([{"key": "OS", "value": "Linux"}, {"key": "Fixture.B-1", "value": " padded "}])
    assert ok["fields"]["parameters"] == [{"key": "OS", "value": "Linux"}, {"key": "Fixture.B-1", "value": "padded"}]
    assert make({"OS": "Linux", "Rig": "B"})["fields"]["parameters"] == [{"key": "OS", "value": "Linux"},
                                                                          {"key": "Rig", "value": "B"}]
    assert make("OS=Linux; Rig = B")["fields"]["parameters"] == [{"key": "OS", "value": "Linux"},
                                                                 {"key": "Rig", "value": "B"}]  # the export's text
    assert make([{"key": "Empty", "value": ""}])["fields"]["parameters"] == [{"key": "Empty", "value": ""}]
    assert "parameters" not in make([])["fields"]
    bad = [
        [{"key": "1st", "value": "x"}], [{"key": "has space", "value": "x"}], [{"key": "", "value": "x"}],
        [{"key": "A" * 65, "value": "x"}], [{"key": "OS", "value": "a"}, {"key": "OS", "value": "b"}],
        [{"key": "A", "value": "x"}, {"key": "a", "value": "x"}, {"key": "A", "value": "y"}],
        [{"key": f"K{i}", "value": "v"} for i in range(51)], [{"key": "OS", "value": "x" * 201}],
        [{"key": "OS", "value": "a;b"}], [{"key": "OS", "value": "line\nbreak"}], [{"key": "OS", "value": "bell\x07"}], [{"key": "OS", "value": 5}],
        [{"key": "OS", "value": "x", "extra": 1}], [{"value": "x"}], ["OS=Linux"], "novalue", 42, {"1x": "y"},
    ]
    for value in bad:
        err = make(value, expect=422)
        assert "parameters" in err["error"]["details"]["fields"], value
    assert make({f"K{i}": "v" for i in range(50)})["fields"]["parameters"][49]["key"] == "K49"  # 50 are fine
    assert make([{"key": "x" * 64, "value": "y" * 200}])


def test_keyvalue_in_tables_documents_and_queries(team, project, db):
    from almlight.modules.io import document_snapshot
    from almlight.modules.projects.models import Project

    c = team["contributor"]
    p = f"/projects/{project}"
    run = mk_run(c, project, parameters=[{"key": "OS", "value": "Linux"}, {"key": "Rig", "value": "B"}])
    csv_text = c.get(f"{p}/export.csv?type=test_run").content.decode("utf-8-sig")
    assert "OS=Linux; Rig=B" in csv_text
    wb = load_workbook(io.BytesIO(c.get(f"{p}/export.xlsx?type=test_run").content))
    header = [cell.value for cell in wb.active[1]]
    assert wb.active.cell(row=2, column=header.index("parameters") + 1).value == "OS=Linux; Rig=B"
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    rows = document_snapshot._field_rows(proj, "test_run", {"parameters": run["fields"]["parameters"]})
    assert ("Parameters", "OS=Linux; Rig=B") in rows
    # nothing a query can compare against
    assert c.get(f"{p}/items?ql=parameters:Linux", expect=422)["error"]["message"].startswith("Unknown query field")
    # the text of the export is accepted by the import
    imported = c.post(f"{p}/items", {"type": "test_run", "title": "Copy",
                                     "fields": {"parameters": "OS=Linux; Rig=B"}}, expect=201)
    assert imported["fields"]["parameters"] == run["fields"]["parameters"]


# --- run templates -----------------------------------------------------------------------------------------------------


def _template(c, project, **fields):
    return new_item(c, project, "test_run_template", fields.pop("title", "Nightly regression"), fields=fields)


def _from(c, project, expect=(200, 201), **body):
    return c.post(f"/projects/{project}/test-runs/from-template", body, expect=expect)


def test_run_from_template_copies_fields_merges_parameters_and_applies_the_rule(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3 = world(c, project)
    tpl = _template(c, project, run_kind="regression", environment="HIL", build="1.0", variant="",
                    parameters=[{"key": "OS", "value": "Linux"}, {"key": "Fixture", "value": "A"}],
                    selection_document=spec["key"])
    out = _from(c, project, template=tpl["key"], build="2.0",
                parameters=[{"key": "OS", "value": "Windows"}, {"key": "New", "value": "x"}])
    run = out["run"]
    assert out["added"] == 3 and out["counts"]["new"] == 3 and out["started"] is False
    assert run["state"] == "planned" and run["title"].startswith("Nightly regression ")
    full = c.get(f"{p}/items/{run['key']}")
    assert full["type_key"] == "test_run"
    f = full["fields"]
    assert (f["run_kind"], f["environment"], f["build"]) == ("regression", "HIL", "2.0")  # copied, then overridden
    assert f["parameters"] == [{"key": "OS", "value": "Windows"}, {"key": "Fixture", "value": "A"},
                               {"key": "New", "value": "x"}]
    assert "selection_document" not in f  # the rule belongs to the template only
    rows = recs(c, project, {"key": run["key"]})
    assert [r["test_case"] for r in rows] == [tc1["key"], tc2["key"], tc3["key"]]
    assert all(r["source"] == "document" and r["document"]["key"] == spec["key"] and not r["pinned"] for r in rows)
    links = c.get(f"{p}/items/{run['key']}/links")
    assert any(lk["type"] == "created_from" and lk["direction"] == "outgoing" and lk["other"]["key"] == tpl["key"]
               for lk in links), links
    back = c.get(f"{p}/items/{tpl['key']}/links")
    assert any(lk["type"] == "created_from" and lk["direction"] == "incoming" and lk["other"]["key"] == run["key"]
               for lk in back)
    summary = c.get(f"{p}/test-runs/{run['key']}/summary")
    assert summary["run"]["template"] == {"key": tpl["key"], "title": "Nightly regression"}
    assert [r["key"] for r in c.get(f"{p}/test-runs?template={tpl['key']}")["items"]] == [run["key"]]
    history = c.get(f"{p}/items/{run['key']}/history")
    assert any(h["summary"] == f"Created {run['key']} from template {tpl['key']}" for h in history)
    # a second run of the template is a second run of the group; the template is not a run
    second = _from(c, project, template=tpl["key"], title="Second", start=True)
    assert second["run"]["title"] == "Second" and second["run"]["state"] == "in_progress" and second["started"] is True
    assert c.get(f"{p}/test-runs?template={tpl['key']}")["total"] == 2 and c.get(f"{p}/test-runs")["total"] == 2
    assert tpl["key"] not in [r["key"] for r in c.get(f"{p}/test-runs")["items"]]


def test_template_rule_baseline_override_live_and_query(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3, base = _frozen_world(c, r, project)
    c.patch(f"{p}/items/{tc1['key']}", {"title": "T1 later"})
    other = r.post(f"{p}/baselines", {"name": "CDR", "scope": spec["key"]}, expect=201)
    tpl = _template(c, project, selection_document=spec["key"], selection_baseline=base["id"])
    frozen = _from(c, project, template=tpl["key"])
    rows = recs(c, project, frozen["run"])
    assert all(x["pinned"] and x["source"] == "baseline" and x["baseline"]["name"] == "PDR" for x in rows)
    assert rows[0]["tested_version_label"] == "A.1"
    live = _from(c, project, template=tpl["key"], baseline="live")
    assert all(not x["pinned"] and x["source"] == "document" for x in recs(c, project, live["run"]))
    assert recs(c, project, live["run"])[0]["tested_version_label"] == "A.2"
    swapped = _from(c, project, template=tpl["key"], baseline=other["id"])
    assert recs(c, project, swapped["run"])[0]["baseline"]["name"] == "CDR"
    # the preview shows what the rule selects, without creating anything
    runs_before = c.get(f"{p}/test-runs")["total"]
    prev = c.post(f"{p}/test-run-templates/{tpl['key']}/preview", {})
    assert prev["dry_run"] is True and keys(prev) == [tc1["key"], tc2["key"], tc3["key"]]
    assert prev["baseline"]["name"] == "PDR" and prev["counts"]["new"] == 3
    live_prev = c.post(f"{p}/test-run-templates/{tpl['key']}/preview", {"baseline": "live"})
    assert live_prev["baseline"] is None
    assert c.get(f"{p}/test-runs")["total"] == runs_before
    # a query rule
    qtpl = _template(c, project, title="By query", selection_query="field.test_level:system")
    res = _from(c, project, template=qtpl["key"])
    assert res["added"] == 3 and {x["source"] for x in recs(c, project, res["run"])} == {"query"}
    manual = _template(c, project, title="Manual")  # no rule: an empty run to fill by hand
    res = _from(c, project, template=manual["key"])
    assert res["added"] == 0 and recs(c, project, res["run"]) == []
    none = c.post(f"{p}/test-run-templates/{manual['key']}/preview", {})
    assert none["candidates"] == [] and none["source"] is None


def test_a_rule_that_cannot_be_applied_creates_no_run(team, project, admin):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec, *_ = world(c, project)
    base = r.post(f"{p}/baselines", {"name": "Small", "scope": spec["key"]}, expect=201)
    other_spec = new_item(c, project, "specification", "Created after the baseline")
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    foreign = far(admin, "PY", "specification", "Foreign")
    runs = c.get(f"{p}/test-runs")["total"]
    for fields in ({"selection_document": "SPEC-999"}, {"selection_document": foreign["key"]},
                   {"selection_document": spec["key"], "selection_baseline": str(uuid.uuid4())},
                   {"selection_document": other_spec["key"], "selection_baseline": base["id"]},
                   {"selection_query": "nosuchfield:1"}, {"selection_document": "TC-1"}):
        tpl = _template(c, project, **fields)
        err = _from(c, project, expect=(404, 422), template=tpl["key"])
        assert err["error"]["message"].startswith(f"The selection rule of {tpl['key']} cannot be applied:"), err
        assert c.get(f"{p}/test-runs")["total"] == runs  # nothing was left behind
        c.post(f"{p}/test-run-templates/{tpl['key']}/preview", {}, expect=422)
    assert not any(it["type"] == "test_run" for it in c.get(f"{p}/items?type=test_run")["items"])
    # invalid parameters and an invalid baseline id of a template fail as a whole as well
    good = _template(c, project, title="Fine")
    _from(c, project, expect=422, template=good["key"], parameters=[{"key": "1bad", "value": "x"}])
    ruled = _template(c, project, title="Ruled", selection_document=spec["key"])
    err = _from(c, project, expect=422, template=ruled["key"], baseline="not-a-uuid")
    assert err["error"]["message"] == "'not-a-uuid' is not a baseline id"
    assert c.get(f"{p}/test-runs")["total"] == runs


def test_template_roles_obsolete_and_non_template_items(team, project):
    c, r, v = team["contributor"], team["reviewer"], team["viewer"]
    p = f"/projects/{project}"
    tpl = _template(c, project)
    v.post(f"{p}/test-runs/from-template", {"template": tpl["key"]}, expect=403)
    v.post(f"{p}/test-run-templates/{tpl['key']}/preview", {}, expect=403)
    run = mk_run(c, project)
    err = _from(c, project, expect=404, template=run["key"])  # a run is not a template
    assert "not a test run template" in err["error"]["message"]
    _from(c, project, expect=404, template="TRT-999")
    req = new_item(c, project, "system_requirement", "R")
    _from(c, project, expect=404, template=req["key"])
    c.post(f"{p}/test-run-templates/{run['key']}/preview", {}, expect=404)
    c.post(f"{p}/test-runs/from-template", {"template": tpl["key"], "bogus": 1}, expect=422)
    r.post(f"{p}/items/{tpl['key']}/transitions/make_obsolete", {})
    err = _from(c, project, expect=423, template=tpl["key"])
    assert "reactivate it first" in err["error"]["message"]
    r.post(f"{p}/items/{tpl['key']}/transitions/reactivate", {})
    _from(c, project, template=tpl["key"])
    # templates stay out of the run lists and out of the verification status
    assert tpl["key"] not in [x["key"] for x in c.get(f"{p}/test-runs")["items"]]
    c.post(f"{p}/test-runs/{tpl['key']}/records", {"test_cases": []}, expect=404)


def test_templates_are_off_without_type_or_link_in_the_model(team, project):
    c, m = team["contributor"], team["manager"]
    p = f"/projects/{project}"
    tpl = _template(c, project)
    cfg = m.get(f"{p}/config")["config"]
    off = json.loads(json.dumps(cfg))
    off["semantics"]["test_run_template_type"] = None
    m.put(f"{p}/config", {"config": off})
    err = _from(c, project, expect=422, template=tpl["key"])
    assert err["error"]["message"] == "The information model has no test run templates"
    c.post(f"{p}/test-run-templates/{tpl['key']}/preview", {}, expect=422)
    assert c.get(f"{p}/test-runs")["total"] == 0  # the runs list does not depend on templates
    off = json.loads(json.dumps(cfg))
    off["semantics"]["test_run_template_link"] = "no_such_link"
    m.put(f"{p}/config", {"config": off})
    _from(c, project, expect=422, template=tpl["key"])
    m.put(f"{p}/config", {"config": cfg})
    _from(c, project, template=tpl["key"])


def test_projects_of_older_templates_are_offered_the_additions(team, project):
    m = team["manager"]
    p = f"/projects/{project}"
    cfg = m.get(f"{p}/config")["config"]
    old = json.loads(json.dumps(cfg))
    old["item_types"] = [t for t in old["item_types"] if t["key"] != "test_run_template"]
    old["link_types"] = [lt for lt in old["link_types"] if lt["key"] != "created_from"]
    run_type = next(t for t in old["item_types"] if t["key"] == "test_run")
    run_type["fields"] = [f for f in run_type["fields"] if f["key"] not in ("run_kind", "parameters")]
    m.put(f"{p}/config", {"config": old})
    upd = m.get(f"{p}/template-updates")
    assert [t["key"] for t in upd["item_types"]] == ["test_run_template"]
    assert [lt["key"] for lt in upd["link_types"]] == ["created_from"]
    assert {(f["type"], f["key"]) for f in upd["fields"]} == {("test_run", "run_kind"), ("test_run", "parameters")}
    m.post(f"{p}/template-updates", {})
    new = m.get(f"{p}/config")["config"]
    assert any(t["key"] == "test_run_template" for t in new["item_types"])
    assert next(f for t in new["item_types"] if t["key"] == "test_run" for f in t["fields"]
                if f["key"] == "parameters")["type"] == "keyvalue"
    assert m.get(f"{p}/template-updates")["count"] == 0


def test_lean_template_supports_runs_and_templates(admin, make_user):
    admin.post("/projects", {"key": "LN", "name": "Lean", "template": "lean_requirements"})
    c, _ = make_user("contributor", "LN", "leanc")
    cfg = c.get("/projects/LN/config")["config"]
    assert {"test_run", "test_run_template"} <= {t["key"] for t in cfg["item_types"]}
    assert "created_from" in {lt["key"] for lt in cfg["link_types"]}
    spec = new_item(c, "LN", "specification", "Lean spec")
    tc = new_item(c, "LN", "test_case", "Lean case", parent=spec["key"])
    tpl = new_item(c, "LN", "test_run_template", "Lean template",
                   fields={"selection_document": spec["key"], "parameters": {"Browser": "Firefox"}})
    out = c.post("/projects/LN/test-runs/from-template", {"template": tpl["key"], "start": True}, expect=201)
    assert out["added"] == 1 and out["run"]["state"] == "in_progress"
    rec = c.get(f"/projects/LN/test-runs/{out['run']['key']}/records")[0]
    assert rec["test_case"] == tc["key"] and rec["steps"] == []  # lean test cases have no step list
    c.patch(f"/projects/LN/test-runs/{out['run']['key']}/records/{rec['id']}", {"result": "passed"})
    c.post(f"/projects/LN/items/{out['run']['key']}/transitions/complete", {})
    s = c.get(f"/projects/LN/test-runs/{out['run']['key']}/summary")
    assert s["progress"]["pct"] == 100 and s["run"]["parameters"] == [{"key": "Browser", "value": "Firefox"}]
    assert s["defects"] == {"count": 0, "open_count": 0, "items": []}  # lean has no problem report type
    assert c.get("/projects/LN/test-runs")["total"] == 1


# --- query field "document" ---------------------------------------------------------------------------------------------


def test_query_field_document_means_contained_in(team, project, admin):
    c = team["contributor"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3 = world(c, project)
    other = new_item(c, project, "specification", "Other")
    outside = tc_item(c, project, "Outside", parent=other["key"])
    tc_item(c, project, "Loose")
    found = lambda q: sorted(i["key"] for i in c.get(f"{p}/items", params={"ql": q})["items"])  # noqa: E731
    assert found(f"document:{spec['key']} type:test_case") == sorted([tc1["key"], tc2["key"], tc3["key"]])
    assert len(found(f"document:{spec['key']}")) == 4  # the section too; never the document itself
    assert spec["key"] not in found(f"document:{spec['key']}")
    assert found(f"document:{other['key']}") == [outside["key"]]
    assert found(f"document:({spec['key']} OR {other['key']}) type:test_case") == \
        sorted([tc1["key"], tc2["key"], tc3["key"], outside["key"]])
    assert found(f"document:{spec['key']} document:{other['key']}") == []
    assert len(found(f"type:test_case NOT document:{spec['key']}")) == 2
    assert found("type:test_case document:*") == sorted([tc1["key"], tc2["key"], tc3["key"], outside["key"]])
    assert found("document:SPEC-999") == []
    assert c.post(f"{p}/query/parse", {"text": f"document:{spec['key']}"})["conditions"][0]["field"] == "document"
    # the same key in another project does not leak its contents
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    spec_y = new_item(admin, "PY", "specification", "Y spec")
    tc_item(admin, "PY", "Y case", parent=spec_y["key"])
    assert spec_y["key"] == spec["key"]
    assert len(found(f"document:{spec['key']}")) == 4
    assert [i["key"] for i in admin.get("/projects/PY/items", params={"ql": f"document:{spec['key']}"})["items"]] == \
        ["TC-1"]


# --- migration ---------------------------------------------------------------------------------------------------------


def test_migration_is_additive_and_safe_on_existing_records(team, project):
    import os

    from alembic import command
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import inspect

    from almlight.core.db import get_engine

    root = os.path.join(os.path.dirname(__file__), "..")
    cfg = Config(os.path.join(root, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(root, "migrations"))
    head = ScriptDirectory.from_config(cfg).get_heads()
    assert len(head) == 1 and "e3c4d5f6a7b8" in {r.revision for r in ScriptDirectory.from_config(cfg).walk_revisions()}
    c = team["contributor"]
    run = mk_run(c, project)
    cases = [tc_item(c, project, f"T{i}") for i in range(3)]
    sel(c, project, run, {"source": "keys", "keys": [t["key"] for t in reversed(cases)]})
    rows = recs(c, project, run)
    patch(c, project, run, rows[0], {"result": "passed", "comment": "kept", "duration_ms": 7})
    new = {"position", "source", "source_item_id", "baseline_id", "pinned"}
    get_engine().dispose()  # no pooled connection may hold a lock while the schema changes
    try:
        command.downgrade(cfg, "d2b3c4e5f6a7")
        assert not new & {col["name"] for col in inspect(get_engine()).get_columns("test_records")}
        with get_engine().connect() as conn:
            assert conn.execute(text("select count(*) from test_records")).scalar() == 3
    finally:
        command.upgrade(cfg, "head")  # whatever happened above, the shared test database ends at head
        get_engine().dispose()
        with get_engine().connect() as conn:
            assert MigrationContext.configure(conn).get_current_revision() == head[0]
    assert new <= {col["name"] for col in inspect(get_engine()).get_columns("test_records")}
    after = recs(c, project, run)
    assert [r["test_case"] for r in after] == [r["test_case"] for r in rows]  # the same order as before
    assert all(r["source"] == "manual" and r["pinned"] is False and r["position"] is None and r["baseline"] is None
               for r in after)
    first = by_case(after)[rows[0]["test_case"]]
    assert (first["result"], first["comment"], first["duration_ms"]) == ("passed", "kept", 7)


def test_service_level_add_never_takes_a_case_of_another_project(team, project, admin, db):
    from almlight.core.errors import NotFound
    from almlight.modules.identity.models import User
    from almlight.modules.projects.models import Project
    from almlight.modules.verification import service

    c = team["contributor"]
    run = mk_run(c, project)
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    foreign = far(admin, "PY", "test_case", "Foreign")
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    actor = db.execute(select(User).where(User.username == "admin")).scalar_one()
    run_row = db.execute(select(Item).where(Item.project_id == proj.id, Item.key == run["key"])).scalar_one()
    foreign_row = db.execute(select(Item).where(Item.id == uuid.UUID(foreign["id"]))).scalar_one()
    with pytest.raises(NotFound):
        service.add_test_cases(db, proj, actor, run_row, [foreign_row])
    assert db.execute(select(Record)).first() is None


def test_functional_views_prefer_the_result_on_the_current_version(admin, make_user):
    from test_functional import Product, chain_world, nodes

    s = Product(admin, make_user, "RV")
    w = chain_world(s)
    spec = s.item("specification", "Late specification")
    late = s.test("Late test", verifies=[w.sys])
    s.link("contains", spec, late)
    base = s.r.post(f"{s.p}/baselines", {"name": "B", "scope": spec}, expect=201)
    s.c.patch(f"{s.p}/items/{late}", {"title": "Late test, edited"})
    s.run(late, "failed")  # on the current version
    old = s.item("test_run", "Frozen run")
    s.c.post(f"{s.p}/test-runs/{old}/selection?dry_run=false",
             {"source": "document", "document": spec, "baseline": base["id"]})
    rec = s.c.get(f"{s.p}/test-runs/{old}/records")[0]
    assert rec["tested_version_no"] == 1
    s.c.patch(f"{s.p}/test-runs/{old}/records/{rec['id']}", {"result": "passed"})  # later, but on the old version
    statuses = {n["key"]: n["status"] for n in nodes(s.chain(w.chain), "tests")}
    assert statuses[late] == "failed" and statuses[w.tc1] == "passed"


# --- fix round B1 -------------------------------------------------------------------------------------------------------


def _failed_record(c, project, title="Run"):
    run, tc = mk_run(c, project, title), tc_item(c, project, f"T {title}")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    c.post(f"/projects/{project}/items/{run['key']}/transitions/start", {})
    rec = recs(c, project, run)[0]
    patch(c, project, run, rec, {"result": "failed"})
    return run, rec


def test_completed_and_aborted_runs_refuse_defects_and_results(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    done, rec = _failed_record(c, project, "Done")
    c.post(f"{p}/items/{done['key']}/transitions/complete", {})
    c.post(f"{p}/test-runs/{done['key']}/records/{rec['id']}/defect", {"step": 1}, expect=423)
    patch(c, project, done, rec, {"result": "passed"}, expect=423)
    patch(c, project, done, rec, {"comment": "late"}, expect=423)
    aborted, rec2 = _failed_record(c, project, "Aborted")
    c.post(f"{p}/items/{aborted['key']}/transitions/abort", {"comment": "rig broke"})
    c.post(f"{p}/test-runs/{aborted['key']}/records/{rec2['id']}/defect", {}, expect=423)
    patch(c, project, aborted, rec2, {"result": "passed"}, expect=423)
    assert all(r["defect"] is None for r in recs(c, project, done) + recs(c, project, aborted))
    assert c.get(f"{p}/items?type=problem_report")["total"] == 0  # no problem report was created behind the 423
    # an open run still takes a defect
    open_run, rec3 = _failed_record(c, project, "Open")
    c.post(f"{p}/test-runs/{open_run['key']}/records/{rec3['id']}/defect", {}, expect=201)


def test_result_limits_and_audit_details_are_bounded(team, project, db):
    from almlight.modules.audit.models import AuditEntry

    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    patch(c, project, run, rec, {"duration_ms": -1}, expect=422)
    patch(c, project, run, rec, {"duration_ms": 2**31}, expect=422)
    patch(c, project, run, rec, {"duration_ms": 2**31 - 1})
    patch(c, project, run, rec, {"comment": "x" * 5001}, expect=422)
    p = f"/projects/{project}"
    c.post(f"{p}/test-runs/{run['key']}/records/{rec['id']}/defect", {"title": "t" * 501}, expect=422)
    c.post(f"{p}/test-runs/{run['key']}/records/{rec['id']}/defect", {"description": "d" * 20_001}, expect=422)
    c.post(f"{p}/test-runs/{run['key']}/records/{rec['id']}/defect", {"step": 0}, expect=422)
    patch(c, project, run, rec, {"step_results": [{"result": "passed"}] * 301}, expect=422)
    big = patch(c, project, run, rec, {"result": "passed", "comment": "y" * 4000})[0]
    assert len(big["comment"]) == 4000  # the record keeps the whole comment ...
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "testrun.result")
                       .order_by(AuditEntry.id.desc())).scalars().first()
    assert len(entry.details["comment"]) == 500  # ... the audit entry a bounded part of it


def test_audit_entry_records_the_previous_result(team, project, db):
    from almlight.modules.audit.models import AuditEntry

    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    first = patch(c, project, run, rec, {"result": "passed"})[0]
    patch(c, project, run, rec, {"result": "failed"})
    entries = db.execute(select(AuditEntry).where(AuditEntry.action == "testrun.result")
                         .order_by(AuditEntry.id)).scalars().all()
    assert entries[0].details["previous"] == {"result": "not_run", "executed_by": None, "executed_at": None,
                                              "version_no": 1}
    prev = entries[1].details["previous"]
    assert prev["result"] == "passed" and prev["version_no"] == 1 and prev["executed_by"]
    assert prev["executed_at"] and datetime.fromisoformat(prev["executed_at"]) <= datetime.now(UTC)
    assert first["executed_at"]


def test_removal_audit_is_bounded(team, project, db):
    from almlight.modules.audit.models import AuditEntry

    c = team["contributor"]
    run = mk_run(c, project)
    cases = [tc_item(c, project, f"B{i}") for i in range(205)]
    sel(c, project, run, {"source": "keys", "keys": [t["key"] for t in cases]})
    out = c.post(f"/projects/{project}/test-runs/{run['key']}/records/remove",
                 {"record_ids": [r["id"] for r in recs(c, project, run)]})
    assert out["removed"] == 205
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "testrun.cases_removed")).scalars().one()
    assert len(entry.related_ids) <= 201 and len(entry.details["removed"]) == 200


def test_nul_characters_are_a_422_everywhere(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    runs = c.get(f"{p}/test-runs")["total"]
    tpl = _template(c, project)
    cases = [
        ("post", f"{p}/test-runs/{run['key']}/selection", {"source": "keys", "keys": ["TC\x00-1"]}),
        ("post", f"{p}/test-runs/{run['key']}/selection", {"source": "document", "document": "SPEC\x00"}),
        ("post", f"{p}/test-runs/{run['key']}/selection", {"source": "query", "query": {"q": "a\x00b"}}),
        ("get", f"{p}/baselines?contains=%00", None),
        ("patch", f"{p}/test-runs/{run['key']}/records/{rec['id']}", {"defect": "PR-\x001"}),
        ("post", f"{p}/test-runs/from-template", {"template": tpl["key"], "build": "1.\x002"}),
        ("post", f"{p}/test-runs/from-template", {"template": "TRT\x00-1"}),
        ("post", f"{p}/test-runs/{run['key']}/records/{rec['id']}/defect", {"title": "bad\x00title"}),
    ]
    for method, url, body in cases:
        res = getattr(c, method)(url, expect=422) if body is None else getattr(c, method)(url, body, expect=422)
        assert res["error"]["code"] == "validation_failed", (url, res)
    assert res["error"]["message"] == "Text must not contain NUL characters"
    assert c.get(f"{p}/test-runs")["total"] == runs and len(recs(c, project, run)) == 1  # nothing was left behind
    # the German message
    de = c.post(f"{p}/test-runs/{run['key']}/selection", {"source": "keys", "keys": ["TC\x00"]}, expect=422,
                headers={"Accept-Language": "de"})
    assert de["error"]["message"] == "Text darf keine NUL-Zeichen enthalten"
    # a comment with NUL is not refused: the NUL is dropped
    assert patch(c, project, run, rec, {"comment": "a\x00b"})[0]["comment"] == "ab"


def test_request_strings_are_bounded(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    tpl = _template(c, project)
    url = f"{p}/test-runs/{run['key']}/selection"
    c.post(url, {"source": "keys", "keys": ["K" * 41]}, expect=422)
    c.post(url, {"source": "keys", "keys": [tc["key"]], "include": ["K" * 41]}, expect=422)
    c.post(url, {"source": "document", "document": "D" * 41}, expect=422)
    c.post(url, {"source": "keys", "keys": [tc["key"]] * 1001}, expect=422)
    for field, value in (("build", "b" * 2001), ("environment", "e" * 2001), ("title", "t" * 501),
                         ("template", "T" * 41), ("baseline", "b" * 41), ("variant", "V" * 33),
                         ("planned_date", "2" * 33)):
        c.post(f"{p}/test-runs/from-template", {"template": tpl["key"], field: value} if field != "template"
               else {"template": value}, expect=422)
    many = [{"key": f"K{i}", "value": "v"} for i in range(101)]
    c.post(f"{p}/test-runs/from-template", {"template": tpl["key"], "parameters": many}, expect=422)
    c.post(f"{p}/test-runs/from-template", {"template": tpl["key"],
                                            "parameters": [{"key": f"K{i}", "value": "v"} for i in range(51)]},
           expect=422)  # within the outer bound, but more than a field may hold
    assert c.get(f"{p}/test-runs")["total"] == 1


def test_comment_and_duration_count_as_evidence_for_removal(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run = mk_run(c, project)
    cases = [tc_item(c, project, f"T{i}") for i in range(3)]
    sel(c, project, run, {"source": "keys", "keys": [t["key"] for t in cases]})
    a, b, plain = (by_case(recs(c, project, run))[t["key"]] for t in cases)
    patch(c, project, run, a, {"comment": "rig was cold"})
    patch(c, project, run, b, {"duration_ms": 120})
    out = c.post(f"{p}/test-runs/{run['key']}/records/remove",
                 {"record_ids": [a["id"], b["id"], plain["id"]]})
    assert out["removed"] == 1 and {x["id"] for x in out["refused"]} == {a["id"], b["id"]}


def test_a_result_may_only_name_a_problem_report_as_its_defect(team, project):
    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    req = new_item(c, project, "system_requirement", "R")
    err = patch(c, project, run, rec, {"defect": req["key"]}, expect=422)
    assert err["error"]["message"] == f"{req['key']} is not a defect (problem report)"
    patch(c, project, run, rec, {"defect": tc["key"]}, expect=422)
    pr = new_item(c, project, "problem_report", "A problem")
    assert patch(c, project, run, rec, {"defect": pr["key"]})[0]["defect"] == pr["key"]


def test_huge_exports_are_refused_with_steps_but_not_without(team, project, monkeypatch):
    from almlight.modules.verification import export

    c = team["contributor"]
    p = f"/projects/{project}"
    run, *_ = metrics_world(c, project)  # 6 cases x 2 steps
    monkeypatch.setattr(export, "MAX_STEP_ROWS", 5)
    for fmt in ("xlsx", "json"):
        res = raw(c, f"{p}/test-runs/{run['key']}/export.{fmt}")
        assert res.status_code == 422 and "more than 5 step rows" in res.json()["error"]["message"]
        assert raw(c, f"{p}/test-runs/{run['key']}/export.{fmt}?steps=false").status_code == 200
    assert raw(c, f"{p}/test-runs/{run['key']}/export.csv").status_code == 200
    monkeypatch.setattr(export, "MAX_STEP_ROWS", 12)
    assert raw(c, f"{p}/test-runs/{run['key']}/export.xlsx").status_code == 200


def test_link_filter_in_never_matches_items_of_another_project(team, project, admin, db):
    from almlight.modules.items.models import Item as ItemRow
    from almlight.modules.links.models import Link

    c = team["contributor"]
    p = f"/projects/{project}"
    req = new_item(c, project, "system_requirement", "R")
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    foreign = far(admin, "PY", "test_case", "Foreign verifier")
    own = db.execute(select(ItemRow).where(ItemRow.id == uuid.UUID(req["id"]))).scalar_one()
    src = db.execute(select(ItemRow).where(ItemRow.id == uuid.UUID(foreign["id"]))).scalar_one()
    # the API refuses a link across projects; a stray row must still not make PX see it through a key
    db.add(Link(project_id=own.project_id, type_key="verifies", source_id=src.id, target_id=own.id))
    db.commit()
    got = c.get(f"{p}/items", params={"ql": f"link.verifies.in:{foreign['key']}"})
    assert got["total"] == 0


def test_a_custom_field_named_document_keeps_its_meaning(team, project):
    c, m = team["contributor"], team["manager"]
    p = f"/projects/{project}"
    cfg = m.get(f"{p}/config")["config"]
    req_type = next(t for t in cfg["item_types"] if t["key"] == "system_requirement")
    req_type["fields"].append({"key": "document", "label": "Document reference", "type": "string"})
    m.put(f"{p}/config", {"config": cfg})
    tagged = new_item(c, project, "system_requirement", "Tagged", fields={"document": "ABC-1"})
    spec, tc1, *_ = world(c, project)
    found = [i["key"] for i in c.get(f"{p}/items", params={"ql": "document:ABC-1"})["items"]]
    assert found == [tagged["key"]]  # the field, not "contained in"
    assert [i["key"] for i in c.get(f"{p}/items", params={"ql": f"document:{spec['key']}"})["items"]] == []
    # the parser keeps it as a field condition, and formats it back the same
    parsed = c.post(f"{p}/query/parse", {"text": "document:ABC-1"})
    assert parsed["conditions"][0]["field"] == "field.document"
    assert c.post(f"{p}/query/format", {"conditions": parsed["conditions"]})["text"] == "field.document:ABC-1"


def test_reqif_carries_keyvalue_fields_as_text(team, project, db):
    from almlight.modules.io import reqif_import
    from almlight.modules.projects.models import Project

    c, m = team["contributor"], team["manager"]
    p = f"/projects/{project}"
    cfg = m.get(f"{p}/config")["config"]
    next(t for t in cfg["item_types"] if t["key"] == "system_requirement")["fields"].append(
        {"key": "settings", "label": "Settings", "type": "keyvalue"})
    m.put(f"{p}/config", {"config": cfg})
    spec = new_item(c, project, "specification", "Spec")
    new_item(c, project, "system_requirement", "With settings", parent=spec["key"],
             fields={"settings": [{"key": "OS", "value": "Linux"}, {"key": "Rig", "value": "B"}]})
    xml = c.get(f"/projects/{project}/items/{spec['key']}/reqif").content.decode("utf-8")
    assert "OS=Linux; Rig=B" in xml and "{'key'" not in xml  # not the Python repr of the list
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    target = proj.model.item_type("system_requirement")
    assert reqif_import._field_value(target, "settings", "OS=Linux; Rig=B") == "OS=Linux; Rig=B"
    assert reqif_import._field_value(target, "settings", ["OS=Linux", "Rig=B"]) == "OS=Linux; Rig=B"
    made = c.post(f"{p}/items", {"type": "system_requirement", "title": "Imported",
                                 "fields": {"settings": reqif_import._field_value(target, "settings", ["OS=Linux"])}},
                  expect=201)
    assert made["fields"]["settings"] == [{"key": "OS", "value": "Linux"}]


def test_retest_effort_counts_per_variant_from_grouped_records(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    var_a = new_item(c, project, "variant", "Variant A", fields={"selection": ["FA"]})
    var_b = new_item(c, project, "variant", "Variant B", fields={"selection": ["FB"]})
    cases = [tc_item(c, project, f"K{i}") for i in range(3)]
    run_a = mk_run(c, project, "For A", variant=var_a["key"])
    sel(c, project, run_a, {"source": "keys", "keys": [t["key"] for t in cases[:2]]})
    for rec in recs(c, project, run_a):
        patch(c, project, run_a, rec, {"result": "passed"})
    run_any = mk_run(c, project, "Any variant")
    sel(c, project, run_any, {"source": "keys", "keys": [cases[2]["key"]]})
    patch(c, project, run_any, recs(c, project, run_any)[0], {"result": "failed"})
    kpi = c.get(f"{p}/kpis/retest-effort")
    rows = {r["variant"]: r for r in kpi["variants"]}
    assert (rows[var_a["key"]]["passed_current"], rows[var_a["key"]]["failed"]) == (2, 1)  # + the run without variant
    assert (rows[var_b["key"]]["passed_current"], rows[var_b["key"]]["never_run"], rows[var_b["key"]]["failed"]) == \
        (0, 2, 1)  # a run of variant A says nothing about B; the run without a variant counts for every variant
    assert kpi["overall"]["passed_current"] == 2 and kpi["overall"]["failed"] == 1


def test_preview_applies_the_variant_of_the_template(team, project):
    c = team["contributor"]
    spec = new_item(c, project, "specification", "Spec")
    only_a = tc_item(c, project, "Only A", parent=spec["key"], applicability="FA")
    only_b = tc_item(c, project, "Only B", parent=spec["key"], applicability="FB")
    both = tc_item(c, project, "Both", parent=spec["key"])
    var = new_item(c, project, "variant", "Variant A", fields={"selection": ["FA"]})
    tpl = _template(c, project, selection_document=spec["key"], variant=var["key"])
    prev = c.post(f"/projects/{project}/test-run-templates/{tpl['key']}/preview", {})
    assert keys(prev) == [only_a["key"], both["key"]]
    run = _from(c, project, template=tpl["key"])
    assert [r["test_case"] for r in recs(c, project, run["run"])] == keys(prev)  # the same as the run gets
    assert only_b["key"] not in keys(prev)
    # an explicit variant in the preview wins; a template whose variant is no variant selects everything
    other = c.post(f"/projects/{project}/test-run-templates/{tpl['key']}/preview", {"variant": "VAR-99"}, expect=422)
    assert other["error"]["message"].startswith(f"The selection rule of {tpl['key']} cannot be applied:")
    loose = _template(c, project, title="Loose", selection_document=spec["key"], variant="not-a-variant")
    assert len(keys(c.post(f"/projects/{project}/test-run-templates/{loose['key']}/preview", {}))) == 3


def test_a_following_record_is_pinned_by_a_later_baseline_or_pin_selection(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    spec, tc1, tc2, tc3, base = _frozen_world(c, r, project)
    for tc in (tc1, tc2):
        c.patch(f"{p}/items/{tc['key']}", {"title": f"{tc['title']} v2"})
    run = mk_run(c, project)
    sel(c, project, run, {"source": "keys", "keys": [tc1["key"], tc2["key"]]})  # both follow the head (A.2)
    patch(c, project, run, by_case(recs(c, project, run))[tc2["key"]], {"result": "passed"})  # tc2 executed on A.2
    body = {"source": "document", "document": spec["key"], "baseline": base["id"]}
    prev = sel(c, project, run, body, dry=True)
    assert status_of(prev) == {tc1["key"]: "pinned_existing", tc2["key"]: "version_conflict",
                               tc3["key"]: "new"}
    assert prev["counts"]["pinned_existing"] == 1 and prev["counts"]["version_conflict"] == 1
    assert by_case(recs(c, project, run))[tc1["key"]]["pinned"] is False  # a preview changes nothing
    out = sel(c, project, run, body)
    assert out["added"] == 1  # only tc3 is new; pinning an existing record is not an addition
    rows = by_case(out["records"])
    one = rows[tc1["key"]]
    assert one["pinned"] is True and one["source"] == "baseline" and one["baseline"]["name"] == "PDR"
    assert one["tested_version_label"] == "A.1" and one["outdated"] is True and one["follows_current"] is False
    assert rows[tc2["key"]]["pinned"] is False and rows[tc2["key"]]["tested_version_no"] == 2  # left alone
    history = c.get(f"{p}/items/{run['key']}/history")
    assert any(h["summary"].startswith("Pinned 1 test case") for h in history)
    # a plain "freeze versions" selection pins a following record on its current version
    run2, tc4 = mk_run(c, project, "Second"), tc_item(c, project, "Four")
    sel(c, project, run2, {"source": "keys", "keys": [tc4["key"]]})
    res = sel(c, project, run2, {"source": "keys", "keys": [tc4["key"]], "pin": True})
    assert res["pinned"] is True and res["added"] == 0 and res["counts"]["pinned_existing"] == 1
    assert recs(c, project, run2)[0]["pinned"] is True
    c.patch(f"{p}/items/{tc4['key']}", {"title": "Four v2"})
    assert recs(c, project, run2)[0]["outdated"] is True and recs(c, project, run2)[0]["tested_version_no"] == 1


def test_service_add_resolves_by_item_id_not_by_key(team, project, admin, db):
    from almlight.core.errors import NotFound
    from almlight.modules.identity.models import User
    from almlight.modules.projects.models import Project
    from almlight.modules.verification import service

    c = team["contributor"]
    own = tc_item(c, project, "Own TC-1")
    run = mk_run(c, project)
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    foreign = tc_item(admin, "PY", "Foreign TC-1")
    assert own["key"] == foreign["key"]  # the same key in two projects
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    actor = db.execute(select(User).where(User.username == "admin")).scalar_one()
    run_row = db.execute(select(Item).where(Item.project_id == proj.id, Item.key == run["key"])).scalar_one()
    foreign_row = db.execute(select(Item).where(Item.id == uuid.UUID(foreign["id"]))).scalar_one()
    own_row = db.execute(select(Item).where(Item.id == uuid.UUID(own["id"]))).scalar_one()
    with pytest.raises(NotFound):
        service.add_test_cases(db, proj, actor, run_row, [foreign_row])  # not our TC-1 under the same key
    assert db.execute(select(Record)).first() is None
    assert service.add_test_cases(db, proj, actor, run_row, [own_row, own_row]) == 1
    assert db.execute(select(Record.test_case_id)).scalars().all() == [own_row.id]


def test_saved_step_results_fix_the_version_of_a_record(team, project, db):
    from almlight.modules.audit.models import AuditEntry

    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    out = patch(c, project, run, rec, {"step_results": [{"result": "passed"}, {"result": "not_run"}]})[0]
    assert out["result"] == "not_run" and out["follows_current"] is False and out["tested_version_label"] == "A.1"
    c.patch(f"/projects/{project}/items/{tc['key']}", {"fields": {"test_steps": [{"step": "x", "expected": "y"}]}})
    out = recs(c, project, run)[0]
    assert out["outdated"] is True and [s["step"] for s in out["steps"]] == ["s1", "s2"]  # the steps it was worked on
    assert len(out["step_results"]) == 2
    out = patch(c, project, run, rec, {"result": "not_run"})[0]  # a reset of the result keeps the evidence
    assert len(out["step_results"]) == 2 and out["follows_current"] is False and out["outdated"] is True
    assert [s["step"] for s in out["steps"]] == ["s1", "s2"]
    # only an explicit empty list clears them; the audit entry keeps what was there
    out = patch(c, project, run, rec, {"step_results": []})[0]
    assert out["step_results"] == [] and out["follows_current"] is True and out["outdated"] is False
    assert [s["step"] for s in out["steps"]] == ["x"]
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "testrun.result")
                       .order_by(AuditEntry.id.desc())).scalars().first()
    old = entry.details["previous"]["step_results"]
    assert old["count"] == 2 and [s["result"] for s in old["first"]] == ["passed", "not_run"]
    assert entry.details["steps"] == []


def test_keys_and_ids_of_one_case_are_one_candidate(team, project):
    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    res = sel(c, project, run, {"source": "keys", "keys": [tc["key"], tc["id"], tc["key"].lower()]}, dry=True)
    assert keys(res) == [tc["key"]] and res["counts"]["new"] == 1
    out = sel(c, project, run, {"source": "keys", "keys": [tc["id"], tc["key"]]})
    assert out["added"] == 1 and len(recs(c, project, run)) == 1  # no unique violation, no 409
    assert sel(c, project, run, {"source": "keys", "keys": [tc["key"]], "pin": True}, dry=True)["pinned"] is True
    assert sel(c, project, run, {"source": "keys", "keys": [tc["key"]]}, dry=True)["pinned"] is False


def test_nothing_foreign_shows_through_a_stray_record(team, project, admin, db):
    from sqlalchemy import update

    c = team["contributor"]
    p = f"/projects/{project}"
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    pr_y = far(admin, "PY", "problem_report", "Foreign problem")
    spec_y = far(admin, "PY", "specification", "Foreign spec")
    base_y = admin.post("/projects/PY/baselines", {"name": "Foreign baseline"}, expect=201)
    rec = recs(c, project, run)[0]
    db.execute(update(Record).where(Record.id == uuid.UUID(rec["id"])).values(
        defect_id=uuid.UUID(pr_y["id"]), source_item_id=uuid.UUID(spec_y["id"]), baseline_id=uuid.UUID(base_y["id"])))
    db.commit()
    row = recs(c, project, run)[0]
    assert (row["defect"], row["document"], row["baseline"]) == (None, None, None)
    summary = c.get(f"{p}/test-runs/{run['key']}/summary")
    assert summary["defects"]["count"] == 0
    assert summary["sources"][0]["document"] is None and summary["sources"][0]["baseline"] is None


# --- control review (round B2) ---------------------------------------------------------------------------------------


def test_add_records_with_an_overlong_key_is_a_422_not_a_500(team, project):
    c = team["contributor"]
    run = mk_run(c, project)
    long_key = ", ".join(f"TC-{i}" for i in range(1, 12))  # a pasted list, longer than any key
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [long_key]}, expect=422)


def test_a_template_rule_with_an_overlong_document_is_a_rule_error(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    tpl = _template(c, project, selection_document="SPEC-3 (Transmitter test specification v1, long)")
    before = c.get(f"{p}/test-runs")["total"]
    err = c.post(f"{p}/test-run-templates/{tpl['key']}/preview", {}, expect=422)
    assert "cannot be applied" in err["error"]["message"]
    err = _from(c, project, template=tpl["key"], expect=422)
    assert "cannot be applied" in err["error"]["message"]
    assert c.get(f"{p}/test-runs")["total"] == before  # all or nothing: no run was created


def test_include_accepts_item_ids(team, project):
    c = team["contributor"]
    spec, tc1, tc2, tc3 = world(c, project)
    run = mk_run(c, project)
    out = sel(c, project, run, {"source": "document", "document": spec["key"], "include": [tc2["id"]]})
    assert out["added"] == 1 and [r["test_case"] for r in recs(c, project, run)] == [tc2["key"]]


def test_clearing_step_results_keeps_a_result_set_without_steps(team, project):
    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    out = patch(c, project, run, rec, {"result": "passed"})[0]
    executed_at = out["executed_at"]
    out = patch(c, project, run, rec, {"step_results": []})[0]  # result absent: only the steps are cleared
    assert out["result"] == "passed" and out["executed_at"] == executed_at and out["follows_current"] is False


def test_from_template_refuses_an_unknown_variant_before_creating_a_run(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    spec, *_ = world(c, project)
    tpl = _template(c, project, selection_document=spec["key"])
    before = c.get(f"{p}/test-runs")["total"]
    c.post(f"{p}/test-run-templates/{tpl['key']}/preview", {"variant": "VAR-99"}, expect=422)
    err = _from(c, project, template=tpl["key"], variant="VAR-99", expect=422)
    assert "VAR-99" in err["error"]["message"]
    assert c.get(f"{p}/test-runs")["total"] == before


def test_default_run_title_of_a_long_template_title_fits(team, project):
    c = team["contributor"]
    tpl = _template(c, project, title="T" * 495)
    out = _from(c, project, template=tpl["key"])
    assert len(out["run"]["title"]) <= 500 and out["run"]["title"].startswith("T" * 400)


def test_a_comment_fixes_the_version_of_a_record(team, project):
    c = team["contributor"]
    run, tc = mk_run(c, project), tc_item(c, project, "T")
    sel(c, project, run, {"source": "keys", "keys": [tc["key"]]})
    rec = recs(c, project, run)[0]
    out = patch(c, project, run, rec, {"comment": "Rig B failed at step 2"})[0]
    assert out["result"] == "not_run" and out["follows_current"] is False
    c.patch(f"/projects/{project}/items/{tc['key']}", {"fields": {"test_steps": [{"step": "x", "expected": "y"}]}})
    out = recs(c, project, run)[0]
    assert out["outdated"] is True and [s["step"] for s in out["steps"]] == ["s1", "s2"]  # the version commented on
