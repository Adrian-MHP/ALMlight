import io
import json
from xml.etree import ElementTree as ET

from conftest import approve, new_item
from openpyxl import load_workbook

JUNIT = b"""<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="sensor" tests="3">
    <testcase classname="sensor.range" name="test_full_scale" time="0.12"/>
    <testcase classname="sensor.output" name="test_TC-2_current_loop" time="0.30">
      <failure message="expected 20.0 mA, got 19.2 mA">assert ...</failure>
    </testcase>
    <testcase classname="sensor.other" name="test_unmapped" time="0.01"/>
  </testsuite>
</testsuites>"""


def _verified_setup(c, project):
    req = new_item(c, project, "system_requirement", "Measure 0-10 bar")
    tc1 = new_item(c, project, "test_case", "Full-scale test", fields={"automation_id": "sensor.range.test_full_scale"})
    tc2 = new_item(c, project, "test_case", "Current loop test")
    for tc in (tc1, tc2):
        c.post(f"/projects/{project}/links", {"type": "verifies", "source": tc["key"], "target": req["key"]})
    return req, tc1, tc2


def test_manual_test_run_and_status(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    req, tc1, tc2 = _verified_setup(c, project)
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "not_run"
    run = new_item(c, project, "test_run", "Lab run 1")
    records = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [tc1["key"], tc2["key"]]})
    assert [r["result"] for r in records] == ["not_run", "not_run"]
    c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [req["key"]]}, expect=422)
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    blocked = c.post(f"{p}/items/{run['key']}/transitions/complete", {}, expect=409)
    assert "not executed" in blocked["error"]["details"]["blocked_by"][0]
    c.patch(f"{p}/test-runs/{run['key']}/records/{records[0]['id']}", {"result": "great"}, expect=422)
    for rec in records:
        c.patch(f"{p}/test-runs/{run['key']}/records/{rec['id']}", {"result": "passed", "duration_ms": 5})
    c.post(f"{p}/items/{run['key']}/transitions/complete", {})
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "passed"
    # Completed runs are frozen.
    c.patch(f"{p}/test-runs/{run['key']}/records/{records[0]['id']}", {"result": "failed"}, expect=423)
    # Changing the requirement makes the verifies links suspect -> re-test needed.
    c.patch(f"{p}/items/{req['key']}", {"title": "Measure 0-16 bar"})
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "retest"
    cov = c.get(f"{p}/coverage?type=system_requirement")
    assert cov["total"] == 1 and cov["with_tests_pct"] == 100 and cov["verified_pct"] == 0


def test_junit_import(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    req, tc1, tc2 = _verified_setup(c, project)
    res = c.post(f"{p}/test-runs/import-junit", files={"file": ("results.xml", io.BytesIO(JUNIT), "text/xml")},
                 data={"build": "1.4.2", "environment": "CI"})
    assert res["matched"] == 2 and res["unmatched"] == ["sensor.other.test_unmapped"]
    assert res["summary"] == {"passed": 1, "failed": 1} and res["state"] == "completed"
    records = c.get(f"{p}/test-runs/{res['run']}/records")
    failed = next(r for r in records if r["test_case"] == tc2["key"])
    assert failed["result"] == "failed" and "19.2" in failed["comment"]
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "failed"
    c.post(f"{p}/test-runs/import-junit", files={"file": ("x.xml", io.BytesIO(b"<not-xml"), "text/xml")},
           expect=422)
    c.post(f"{p}/test-runs/import-junit", files={"file": ("x.xml", io.BytesIO(b"<testsuite/>"), "text/xml")},
           expect=422)


def test_status_reads_leave_the_texts_in_the_database(team, project, db):
    """Verification status, coverage and the CI import's test case index read many test cases: their descriptions and
    search vectors (tens of kilobytes each for imported test reports) must stay deferred, or a large project's reads
    move gigabytes. A deferred column still loads when read, so behaviour is unchanged (the other tests here)."""
    from sqlalchemy import event, inspect, select

    from almlight.modules.items.models import Item
    from almlight.modules.projects.access import SYSTEM_READER
    from almlight.modules.projects.models import Project
    from almlight.modules.verification import service

    c = team["contributor"]
    req, tc1, tc2 = _verified_setup(c, project)
    c.patch(f"/projects/{project}/items/{tc1['key']}", {"description": "A long test report. " * 200})
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    loaded: list[Item] = []  # every item the reads below load (the session's identity map holds them only weakly)

    def collect(target, _context):
        loaded.append(target)

    def unloaded(key: str) -> set[str]:
        return inspect(next(i for i in loaded if i.key == key)).unloaded

    event.listen(Item, "load", collect)
    try:
        index = service._CaseIndex.load(db, proj)
        assert {"description", "search", "attachments"} <= unloaded(tc1["key"])
        assert index.by_key[tc1["key"]].description.startswith("<p>A long test report.")  # still readable on demand
        db.expunge_all()
        loaded.clear()
        target = db.execute(select(Item).where(Item.project_id == proj.id, Item.key == req["key"])).scalar_one()
        status = service.verification_status(db, proj, [target], viewer=SYSTEM_READER)[target.id]
        assert {t["key"] for t in status["tests"]} == {tc1["key"], tc2["key"]}
        assert {"description", "search"} <= unloaded(tc2["key"])
        db.expunge_all()
        loaded.clear()
        cov = service.coverage(db, proj, "system_requirement", viewer=SYSTEM_READER)
        assert cov["rows"][0]["verified_by"] == 2 and {"description", "search"} <= unloaded(req["key"])
    finally:
        event.remove(Item, "load", collect)


def _export(c, project, run_key):
    res = c.get(f"/projects/{project}/test-runs/{run_key}/export-junit")
    return res, ET.fromstring(res.content)


def test_junit_export_structure(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    _, tc1, tc2 = _verified_setup(c, project)
    tc3 = new_item(c, project, "test_case", "Over-range test", fields={"automation_id": "sensor.range.test_over"})
    tc4 = new_item(c, project, "test_case", "Never run")
    run = new_item(c, project, "test_run", "Lab run <1> & \"co\"",
                   fields={"build": "1.4.2", "environment": "Bench & <rig>"})
    recs = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [tc1["key"], tc2["key"], tc3["key"], tc4["key"]]})
    by_tc = {r["test_case"]: r for r in recs}
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    patch = lambda tc, body: c.patch(f"{p}/test-runs/{run['key']}/records/{by_tc[tc['key']]['id']}", body)  # noqa: E731
    patch(tc1, {"result": "passed", "duration_ms": 1500})
    patch(tc2, {"result": "failed", "duration_ms": 500, "comment": "expected 20 mA <got 19.2 mA> & \"more\"\x0b"})
    patch(tc3, {"result": "blocked"})
    res, root = _export(c, project, run["key"])
    assert res.headers["content-type"].startswith("application/xml")
    assert res.headers["content-disposition"] == f'attachment; filename="{run["key"]}-junit.xml"'
    assert res.content.startswith(b"<?xml version='1.0' encoding='utf-8'?>")
    assert root.tag == "testsuites"
    suite = root.find("testsuite")
    assert suite.get("name") == f'{run["key"]} Lab run <1> & "co"'
    attrs = {k: suite.get(k) for k in ("tests", "failures", "errors", "skipped", "time")}
    assert attrs == {"tests": "4", "failures": "1", "errors": "1", "skipped": "1", "time": "2.000"}
    assert suite.get("timestamp") and "T" in suite.get("timestamp")
    props = {pr.get("name"): pr.get("value") for pr in suite.findall("properties/property")}
    assert props == {"run": run["key"], "build": "1.4.2", "environment": "Bench & <rig>"}  # variant unset: omitted
    cases = {tc.get("name"): tc for tc in suite.findall("testcase")}
    assert len(cases) == 4
    full = cases["test_full_scale"]
    assert full.get("classname") == "sensor.range" and full.get("time") == "1.500" and len(full) == 0
    failed = cases[f"{tc2['key']} Current loop test"]
    assert failed.get("classname") == project and failed.get("time") == "0.500"
    assert failed.find("failure").get("message") == 'expected 20 mA <got 19.2 mA> & "more"'  # control char dropped
    assert cases["test_over"].find("error").attrib == {"type": "blocked"}  # no comment -> no message
    never = cases[f"{tc4['key']} Never run"].find("skipped")
    assert never.attrib == {"type": "not_run", "message": "not run"}
    # Read-only roles may export, like they may read the records.
    team["viewer"].get(f"{p}/test-runs/{run['key']}/export-junit")


def test_junit_export_round_trip(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    _, tc1, tc2 = _verified_setup(c, project)  # tc1: dotted automation_id, tc2: none (key in name)
    tc3 = new_item(c, project, "test_case", "Plain id", fields={"automation_id": "plain_test"})
    tc4 = new_item(c, project, "test_case", "Skipped one")
    run = new_item(c, project, "test_run", "Round trip")
    recs = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [t["key"] for t in (tc1, tc2, tc3, tc4)]})
    by_tc = {r["test_case"]: r["id"] for r in recs}
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    results = {tc1["key"]: "passed", tc2["key"]: "failed", tc3["key"]: "passed", tc4["key"]: "skipped"}
    for key, result in results.items():
        c.patch(f"{p}/test-runs/{run['key']}/records/{by_tc[key]}",
                {"result": result, "duration_ms": 250, "comment": "nope" if result == "failed" else None})
    xml = c.get(f"{p}/test-runs/{run['key']}/export-junit").content
    res = c.post(f"{p}/test-runs/import-junit", files={"file": ("rt.xml", io.BytesIO(xml), "text/xml")})
    assert res["matched"] == 4 and res["unmatched"] == []
    again = {r["test_case"]: r for r in c.get(f"{p}/test-runs/{res['run']}/records")}
    assert {k: r["result"] for k, r in again.items()} == results
    assert again[tc2["key"]]["comment"] == "nope" and again[tc1["key"]]["duration_ms"] == 250


def test_junit_export_negative(team, project, make_user):
    c = team["contributor"]
    p = f"/projects/{project}"
    c.get(f"{p}/test-runs/RUN-999/export-junit", expect=404)
    req = new_item(c, project, "system_requirement", "Not a run")
    c.get(f"{p}/test-runs/{req['key']}/export-junit", expect=404)
    run = new_item(c, project, "test_run", "Empty run")
    root = _export(c, project, run["key"])[1]
    assert root.find("testsuite").get("tests") == "0"
    outsider, _ = make_user()
    outsider.get(f"{p}/test-runs/{run['key']}/export-junit", expect=404)  # project existence is not revealed
    c.get(f"/projects/NOPE/test-runs/{run['key']}/export-junit", expect=404)


def test_junit_export_edge_cases(team, project, anon):
    """Automation IDs with a dot at either end and a failure without comment survive the round trip; no login, no export."""
    c = team["contributor"]
    p = f"/projects/{project}"
    edge = {"trailing.": "passed", ".leading": "failed", "a..b": "passed"}
    tcs = {aid: new_item(c, project, "test_case", f"Edge {i}", fields={"automation_id": aid})
           for i, aid in enumerate(edge)}
    run = new_item(c, project, "test_run", "Edge run")
    recs = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [t["key"] for t in tcs.values()]})
    by_tc = {r["test_case"]: r["id"] for r in recs}
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    for aid, result in edge.items():
        c.patch(f"{p}/test-runs/{run['key']}/records/{by_tc[tcs[aid]['key']]}", {"result": result, "duration_ms": 10})
    xml = c.get(f"{p}/test-runs/{run['key']}/export-junit").content
    root = ET.fromstring(xml)
    failure = next(f for f in root.iter("failure"))
    assert failure.get("message") is None and len(root.findall(".//failure")) == 1  # no comment -> no message attribute
    res = c.post(f"{p}/test-runs/import-junit", files={"file": ("e.xml", io.BytesIO(xml), "text/xml")})
    assert res["matched"] == 3 and res["unmatched"] == []
    again = {r["test_case"]: r["result"] for r in c.get(f"{p}/test-runs/{res['run']}/records")}
    assert again == {tcs[aid]["key"]: result for aid, result in edge.items()}
    anon.get(f"{p}/test-runs/{run['key']}/export-junit", expect=401)


def _run_with(c, project, cases, results, title="R"):
    """A started test run holding ``cases`` with the given ``{key: (result, comment, duration_ms)}``."""
    p = f"/projects/{project}"
    run = new_item(c, project, "test_run", title)
    recs = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [t["key"] for t in cases]})
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    for rec in recs:
        result, comment, ms = results[rec["test_case"]]
        c.patch(f"{p}/test-runs/{run['key']}/records/{rec['id']}",
                {"result": result, "comment": comment, "duration_ms": ms})
    return run


def _reimport(c, project, run_key, **data):
    xml = c.get(f"/projects/{project}/test-runs/{run_key}/export-junit").content
    return c.post(f"/projects/{project}/test-runs/import-junit", files={"file": ("x.xml", io.BytesIO(xml), "text/xml")},
                  data=data), xml


def test_junit_blocked_round_trip(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    req, tc1, tc2 = _verified_setup(c, project)
    run = _run_with(c, project, [tc1, tc2], {tc1["key"]: ("passed", None, 5), tc2["key"]: ("blocked", "rig down", 5)})
    res, xml = _reimport(c, project, run["key"])
    root = ET.fromstring(xml)
    assert root.find("testsuite").get("errors") == "1" and root.find("testsuite").get("failures") == "0"
    err = root.find(".//error")
    assert err.attrib == {"type": "blocked", "message": "rig down"}
    again = {r["test_case"]: r for r in c.get(f"{p}/test-runs/{res['run']}/records")}
    assert again[tc2["key"]]["result"] == "blocked" and again[tc2["key"]]["comment"] == "rig down"
    assert again[tc1["key"]]["result"] == "passed" and res["summary"] == {"passed": 1, "blocked": 1}
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "failed"
    # A foreign tool's plain <error> stays a failure.
    foreign = b'<testsuite><testcase name="TC-1 x"><error message="boom"/></testcase></testsuite>'
    res = c.post(f"{p}/test-runs/import-junit", files={"file": ("f.xml", io.BytesIO(foreign), "text/xml")})
    assert res["matched"] == 1 and res["summary"] == {"failed": 1}


def test_junit_not_run_does_not_displace_results(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    req = new_item(c, project, "system_requirement", "Req")
    tc = new_item(c, project, "test_case", "Solo", fields={"automation_id": "solo.test"})
    c.post(f"{p}/links", {"type": "verifies", "source": tc["key"], "target": req["key"]})
    first = _run_with(c, project, [tc], {tc["key"]: ("passed", None, 5)}, "Real")
    c.post(f"{p}/items/{first['key']}/transitions/complete", {})
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "passed"
    pending = new_item(c, project, "test_run", "Pending")
    c.post(f"{p}/test-runs/{pending['key']}/records", {"test_cases": [tc["key"]]})
    res, xml = _reimport(c, project, pending["key"])
    assert ET.fromstring(xml).find(".//skipped").get("type") == "not_run"
    assert res["matched"] == 1 and res["summary"] == {"not_run": 1} and res["state"] != "completed"
    rec = c.get(f"{p}/test-runs/{res['run']}/records")[0]
    assert rec["result"] == "not_run" and rec["executed_at"] is None and rec["executed_by"] is None
    assert rec["duration_ms"] is None
    assert c.get(f"{p}/items/{req['key']}/verification")["status"] == "passed"
    # A foreign <skipped> is a real "skipped" result; a not_run duplicate never beats a passed case.
    mixed = (b'<testsuite><testcase name="solo.test"/>'
             b'<testcase name="solo.test"><skipped type="not_run"/></testcase></testsuite>')
    res = c.post(f"{p}/test-runs/import-junit", files={"file": ("m.xml", io.BytesIO(mixed), "text/xml")})
    assert res["summary"] == {"passed": 1}
    plain = b'<testsuite><testcase name="solo.test"><skipped/></testcase></testsuite>'
    res = c.post(f"{p}/test-runs/import-junit", files={"file": ("p.xml", io.BytesIO(plain), "text/xml")})
    assert res["summary"] == {"skipped": 1}


def test_junit_import_properties_duration_and_ids(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    variants = [new_item(c, project, "variant", f"V{i}", fields={"selection": []})["key"] for i in range(3)]
    tc = new_item(c, project, "test_case", "Padded", fields={"automation_id": "pad.test"})
    a = new_item(c, project, "test_case", "Abc", fields={"automation_id": "abc"})
    b = new_item(c, project, "test_case", "Dot abc", fields={"automation_id": ".abc"})
    run = new_item(c, project, "test_run", "Props",
                   fields={"build": "7.1", "environment": "Rig", "variant": variants[2]})
    recs = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [tc["key"], a["key"], b["key"]]})
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    outcome = {tc["key"]: "passed", a["key"]: "failed", b["key"]: "passed"}
    for rec in recs:
        c.patch(f"{p}/test-runs/{run['key']}/records/{rec['id']}",
                {"result": outcome[rec["test_case"]], "duration_ms": 1001})
    res, _ = _reimport(c, project, run["key"])
    assert res["matched"] == 3 and res["unmatched"] == []
    again = {r["test_case"]: r for r in c.get(f"{p}/test-runs/{res['run']}/records")}
    assert {k: r["result"] for k, r in again.items()} == outcome  # 'abc' and '.abc' are told apart
    assert {r["duration_ms"] for r in again.values()} == {1001}  # no float truncation to 1000
    fields = c.get(f"{p}/items/{res['run']}")["fields"]
    assert (fields["build"], fields["environment"], fields["variant"]) == ("7.1", "Rig", variants[2])
    # Blanks around the JUnit attributes are ignored (stored automation ids are stripped by the field validation).
    padded = b'<testsuite><testcase classname=" pad " name="  test " time="0.0014"/><testcase name=" abc "/></testsuite>'
    res = c.post(f"{p}/test-runs/import-junit", files={"file": ("pad.xml", io.BytesIO(padded), "text/xml")})
    assert res["matched"] == 2 and res["unmatched"] == [] and res["ambiguous"] == []
    assert {r["test_case"] for r in c.get(f"{p}/test-runs/{res['run']}/records")} == {tc["key"], a["key"]}
    # Explicit form fields win over the file's properties.
    res, _ = _reimport(c, project, run["key"], build="9.9", environment="CI")
    fields = c.get(f"{p}/items/{res['run']}")["fields"]
    assert (fields["build"], fields["environment"], fields["variant"]) == ("9.9", "CI", variants[2])
    # The run key property is not adopted as the new run's key.
    assert res["run"] != run["key"]


def _import(c, project, xml: str | bytes, **data):
    raw = xml.encode() if isinstance(xml, str) else xml
    return c.post(f"/projects/{project}/test-runs/import-junit", files={"file": ("t.xml", io.BytesIO(raw), "text/xml")},
                  data=data)


PROPS = ('<properties>{run}<property name="build" value="7.1"/><property name="environment" value="Rig"/>'
         '<property name="variant" value="{variant}"/></properties>')
RUN_PROP = '<property name="run" value="TR-9"/>'


def _suite(variant, run=""):
    return f'<testsuite name="ci">{PROPS.format(run=run, variant=variant)}<testcase classname="x" name="y"/></testsuite>'


def test_junit_import_properties(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    new_item(c, project, "test_case", "Case", fields={"automation_id": "x.y"})
    new_item(c, project, "variant", "V1", fields={"selection": []})
    var2 = new_item(c, project, "variant", "V2", fields={"selection": []})["key"]
    res = _import(c, project, _suite("debug"))  # a foreign CI file
    run = c.get(f"{p}/items/{res['run']}")
    # build / environment come from any file, the foreign "variant" does not (it would hide the run in variant views)
    assert res["matched"] == 1 and run["fields"].get("build") == "7.1" and run["fields"].get("environment") == "Rig"
    assert "variant" not in run["fields"]
    assert run["title"] == "CI run 7.1"  # the default title uses the effective build
    ours = _import(c, project, _suite(var2, RUN_PROP))  # an ALMlight export carries the run property
    assert c.get(f"{p}/items/{ours['run']}")["fields"]["variant"] == var2
    # A variant of another project (unknown here) and over-long values are dropped, not adopted.
    gone = _import(c, project, _suite("VAR-99", RUN_PROP))
    assert "variant" not in c.get(f"{p}/items/{gone['run']}")["fields"]
    long = _import(c, project, _suite(var2, RUN_PROP).replace('value="7.1"', f'value="{"b" * 201}"'))
    assert "build" not in c.get(f"{p}/items/{long['run']}")["fields"]
    # Explicit form fields win; an explicit title is kept.
    res = _import(c, project, _suite(var2, RUN_PROP), variant="VAR-5", build="9", title="Mine")
    run = c.get(f"{p}/items/{res['run']}")
    assert (run["fields"]["variant"], run["fields"]["build"], run["title"]) == ("VAR-5", "9", "Mine")


def test_junit_import_properties_never_break_import(team, project, admin):
    c = team["contributor"]
    p = f"/projects/{project}"
    new_item(c, project, "test_case", "Case", fields={"automation_id": "x.y"})
    cfg = admin.get(f"{p}/config")["config"]
    run_type = next(t for t in cfg["item_types"] if t["key"] == "test_run")
    run_type["fields"] = [f for f in run_type["fields"] if f["key"] not in ("variant", "build")]
    env = next(f for f in run_type["fields"] if f["key"] == "environment")
    env.update(type="enum", options=["lab", "prod"])
    admin.put(f"{p}/config", {"config": cfg})
    # No variant / build field and an invalid enum value: nothing is adopted, the import still succeeds.
    new_item(c, project, "variant", "V1", fields={"selection": []})
    res = _import(c, project, _suite("VAR-1", RUN_PROP))
    assert res["matched"] == 1
    fields = c.get(f"{p}/items/{res['run']}")["fields"]
    assert "variant" not in fields and "build" not in fields and "environment" not in fields
    # A valid enum value is adopted.
    res = _import(c, project, _suite("VAR-1", RUN_PROP).replace('value="Rig"', 'value="lab"'))
    assert c.get(f"{p}/items/{res['run']}")["fields"]["environment"] == "lab"


def test_junit_import_skipped_comment_duration_severity(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    new_item(c, project, "test_case", "Case", fields={"automation_id": "x.y"})
    res = _import(c, project, '<testsuite><testcase classname="x" name="y"><skipped message="no rig"/></testcase></testsuite>')
    rec = c.get(f"{p}/test-runs/{res['run']}/records")[0]
    assert rec["result"] == "skipped" and rec["comment"] == "no rig"
    # A huge but finite time does not overflow the 32-bit column; the result is kept.
    res = _import(c, project, '<testsuite><testcase classname="x" name="y" time="1e30"/></testsuite>')
    rec = c.get(f"{p}/test-runs/{res['run']}/records")[0]
    assert rec["result"] == "passed" and rec["duration_ms"] is None
    # failed > blocked > skipped > passed > not run, whatever the order; equal results keep the first message.
    def verdict(*kinds):
        body = {"failed": '<failure message="f"/>', "blocked": '<error type="blocked" message="b"/>',
                "skipped": "<skipped/>", "passed": "", "not_run": '<skipped type="not_run"/>'}
        cases = "".join(f'<testcase classname="x" name="y">{body[k]}</testcase>' for k in kinds)
        r = _import(c, project, f"<testsuite>{cases}</testsuite>")
        return c.get(f"{p}/test-runs/{r['run']}/records")[0]["result"]
    assert verdict("blocked", "failed") == "failed" and verdict("failed", "blocked") == "failed"
    assert verdict("skipped", "blocked") == "blocked" and verdict("passed", "skipped") == "skipped"
    assert verdict("not_run", "passed") == "passed" and verdict("passed", "not_run") == "passed"


def test_junit_import_ambiguous_automation_id(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    new_item(c, project, "test_case", "First", fields={"automation_id": "dup.test"})
    b = new_item(c, project, "test_case", "Second", fields={"automation_id": "dup.test"})
    only = new_item(c, project, "test_case", "Unique", fields={"automation_id": "uniq.test"})
    doc = ('<testsuite><testcase classname="dup" name="test"/><testcase classname="uniq" name="test"/>'
           f'<testcase classname="dup" name="test_{b["key"]}_x"/></testsuite>')
    res = _import(c, project, doc)
    # The shared id matches neither test case; the case that names an item key still falls back to it.
    assert res["ambiguous"] == ["dup.test"] and res["unmatched"] == ["dup.test"]
    assert {r["test_case"] for r in c.get(f"{p}/test-runs/{res['run']}/records")} == {only["key"], b["key"]}


def test_junit_ambiguous_id_never_falls_back_to_a_shorter_id(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    tc1 = new_item(c, project, "test_case", "One", fields={"automation_id": "pkg.test_x"})
    new_item(c, project, "test_case", "Two", fields={"automation_id": "pkg.test_x"})
    tc3 = new_item(c, project, "test_case", "Three", fields={"automation_id": "test_x"})
    res = _import(c, project, '<testsuite><testcase classname="pkg" name="test_x"/></testsuite>')
    assert res["matched"] == 0 and res["unmatched"] == ["pkg.test_x"] and res["ambiguous"] == ["pkg.test_x"]
    assert c.get(f"{p}/test-runs/{res['run']}/records") == []  # nothing landed on TC-3
    # The key in the name is still a safe way out, and a file that does not touch the duplicate reports none.
    res = _import(c, project, f'<testsuite><testcase classname="pkg" name="test_x_{tc1["key"]}"/>'
                              '<testcase name="test_x"/></testsuite>')
    assert res["ambiguous"] == [] and res["matched"] == 2
    assert {r["test_case"] for r in c.get(f"{p}/test-runs/{res['run']}/records")} == {tc1["key"], tc3["key"]}


def test_junit_export_names_survive_import_strip(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    tc = new_item(c, project, "test_case", "Spaced", fields={"automation_id": "suite. test_a"})
    run = new_item(c, project, "test_run", "Spaced run")
    recs = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [tc["key"]]})
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    c.patch(f"{p}/test-runs/{run['key']}/records/{recs[0]['id']}", {"result": "passed"})
    res, xml = _reimport(c, project, run["key"])
    assert ET.fromstring(xml).find(".//testcase").attrib["name"] == "suite. test_a"
    assert res["matched"] == 1 and res["unmatched"] == []


def test_junit_unknown_duration_and_not_run_run_stays_open(team, project, db):
    from sqlalchemy import func, select

    from almlight.modules.workflow.models import WorkflowEvent

    c = team["contributor"]
    p = f"/projects/{project}"
    tc1 = new_item(c, project, "test_case", "A", fields={"automation_id": "a.one"})
    tc2 = new_item(c, project, "test_case", "B", fields={"automation_id": "a.two"})
    run = new_item(c, project, "test_run", "Mixed")
    recs = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [tc1["key"], tc2["key"]]})
    c.post(f"{p}/items/{run['key']}/transitions/start", {})
    c.patch(f"{p}/test-runs/{run['key']}/records/{recs[0]['id']}", {"result": "passed"})  # no duration given
    c.patch(f"{p}/test-runs/{run['key']}/records/{recs[1]['id']}", {"result": "passed", "duration_ms": 0})
    res, xml = _reimport(c, project, run["key"])
    root = ET.fromstring(xml)
    times = {tcase.get("name"): tcase.get("time") for tcase in root.iter("testcase")}
    assert times == {"one": None, "two": "0.000"} and root.find("testsuite").get("time") == "0.000"
    again = {r["test_case"]: r["duration_ms"] for r in c.get(f"{p}/test-runs/{res['run']}/records")}
    assert again == {tc1["key"]: None, tc2["key"]: 0}  # unknown stays unknown, zero stays zero
    # A run that was only added (all not run) is imported without any automatic workflow step.
    pending = new_item(c, project, "test_run", "Pending")
    c.post(f"{p}/test-runs/{pending['key']}/records", {"test_cases": [tc1["key"], tc2["key"]]})
    res, _ = _reimport(c, project, pending["key"])
    assert res["summary"] == {"not_run": 2} and res["state"] == "planned"
    item_id = c.get(f"{p}/items/{res['run']}")["id"]
    assert db.execute(select(func.count()).select_from(WorkflowEvent).where(WorkflowEvent.item_id == item_id)
                      ).scalar_one() == 0


def test_junit_import_reports_are_capped(team, project):
    c = team["contributor"]
    cases = "".join(f'<testcase classname="c" name="n{i}_{"x" * 300}"/>' for i in range(3))
    res = _import(c, project, f"<testsuite>{cases}</testsuite>")
    assert res["matched"] == 0 and res["unmatched_total"] == 3
    assert all(len(u) <= 200 for u in res["unmatched"])


def test_junit_export_of_shared_automation_id_round_trips(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    tc1 = new_item(c, project, "test_case", "Pressure A", fields={"automation_id": "pkg.test_pressure"})
    tc2 = new_item(c, project, "test_case", "Pressure B", fields={"automation_id": "pkg.test_pressure"})
    tc3 = new_item(c, project, "test_case", "Own id", fields={"automation_id": "pkg.test_own"})
    run = _run_with(c, project, [tc1, tc2, tc3], {tc1["key"]: ("passed", None, 5), tc2["key"]: ("failed", "x", 5),
                                                  tc3["key"]: ("passed", None, 5)})
    res, xml = _reimport(c, project, run["key"])
    names = {t.get("name"): t.get("classname") for t in ET.fromstring(xml).iter("testcase")}
    assert names == {f"{tc1['key']} Pressure A": project, f"{tc2['key']} Pressure B": project, "test_own": "pkg"}
    assert res["matched"] == 3 and res["unmatched"] == [] and res["ambiguous"] == []
    again = {r["test_case"]: r["result"] for r in c.get(f"{p}/test-runs/{res['run']}/records")}
    assert again == {tc1["key"]: "passed", tc2["key"]: "failed", tc3["key"]: "passed"}


def test_junit_ambiguous_id_rescued_by_key_is_not_reported(team, project):
    c = team["contributor"]
    a = new_item(c, project, "test_case", "A")
    aid = f"suite.test_{a['key']}_range"
    c.patch(f"/projects/{project}/items/{a['key']}", {"fields": {"automation_id": aid}})
    new_item(c, project, "test_case", "B", fields={"automation_id": aid})
    res = _import(c, project, f'<testsuite><testcase classname="suite" name="test_{a["key"]}_range"/></testsuite>')
    assert res["matched"] == 1 and res["unmatched"] == [] and res["ambiguous"] == []


def test_junit_import_padded_stored_ids(team, project, db):
    """Only the archive restore can store a padded automation id; an exact id beats a stripped duplicate."""
    from sqlalchemy import update

    from almlight.modules.items.models import Item

    c = team["contributor"]
    p = f"/projects/{project}"
    exact = new_item(c, project, "test_case", "Exact", fields={"automation_id": "x.y"})
    padded = new_item(c, project, "test_case", "Padded twin", fields={"automation_id": "tmp.id"})
    lone = new_item(c, project, "test_case", "Lone", fields={"automation_id": "tmp.lone"})
    for tc, raw in ((padded, " x.y "), (lone, " only.id ")):
        db.execute(update(Item).where(Item.id == tc["id"]).values(fields={"automation_id": raw}))
    db.commit()
    doc = '<testsuite><testcase classname="x" name="y"/><testcase classname="only" name="id"/></testsuite>'
    res = _import(c, project, doc)
    assert res["matched"] == 2 and res["unmatched"] == [] and res["ambiguous"] == []
    assert {r["test_case"] for r in c.get(f"{p}/test-runs/{res['run']}/records")} == {exact["key"], lone["key"]}


def _roundtrip_records(c, project, run_key):
    res, xml = _reimport(c, project, run_key)
    return res, ET.fromstring(xml), {r["test_case"]: r["result"] for r in c.get(
        f"/projects/{project}/test-runs/{res['run']}/records")}


def test_junit_export_never_files_a_result_on_another_test_case(team, project):
    c, m = team["contributor"], team["manager"]
    # (a) a deleted case's id form would hit the live case that owns the bare tail
    old = new_item(c, project, "test_case", "Old", fields={"automation_id": "suite.test_b"})
    live = new_item(c, project, "test_case", "Live", fields={"automation_id": "test_b"})
    run = _run_with(c, project, [old, live], {old["key"]: ("failed", "old", 5), live["key"]: ("passed", None, 5)})
    m.delete(f"/projects/{project}/items/{old['key']}")
    res, root, got = _roundtrip_records(c, project, run["key"])
    assert got == {live["key"]: "passed"} and res["unmatched"] == [f"{project}.{old['key']} Old"]
    assert sorted(t.get("name") for t in root.iter("testcase")) == sorted(["test_b", f"{old['key']} Old"])
    # (b) a deleted case whose id contains the key of a live one (and a title that names another key)
    live5 = new_item(c, project, "test_case", "Five")
    gone = new_item(c, project, "test_case", f"retest of {live5['key']}", fields={"automation_id": f"test_{live5['key']}_x"})
    run = _run_with(c, project, [gone, live5], {gone["key"]: ("failed", "g", 5), live5["key"]: ("passed", None, 5)})
    m.delete(f"/projects/{project}/items/{gone['key']}")
    res, _, got = _roundtrip_records(c, project, run["key"])
    assert got == {live5["key"]: "passed"} and len(res["unmatched"]) == 1


def test_junit_export_case_of_a_former_test_case_type(team, project, db):
    from sqlalchemy import update

    from almlight.modules.items.models import Item

    c = team["contributor"]
    former = new_item(c, project, "test_case", "Former", fields={"automation_id": "shared.id"})
    live = new_item(c, project, "test_case", "Live", fields={"automation_id": "shared.id"})
    run = _run_with(c, project, [former, live], {former["key"]: ("failed", "f", 5), live["key"]: ("passed", None, 5)})
    # the first one's type stops being a test case type (as if the model had changed)
    db.execute(update(Item).where(Item.id == former["id"]).values(type_key="system_requirement"))
    db.commit()
    res, _, got = _roundtrip_records(c, project, run["key"])
    assert got == {live["key"]: "passed"} and res["matched"] == 1 and len(res["unmatched"]) == 1


def test_junit_export_title_with_another_key_cannot_hit_it(team, project):
    c = team["contributor"]
    other = new_item(c, project, "test_case", "Other")
    tc = new_item(c, project, "test_case", f"retest of {other['key']}")
    run = _run_with(c, project, [tc], {tc["key"]: ("passed", None, 5)})
    res, root, got = _roundtrip_records(c, project, run["key"])
    assert got == {tc["key"]: "passed"} and res["unmatched"] == []  # the first key in the name is its own


def test_junit_export_last_resort_name_resolves_to_nothing(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    tc = new_item(c, project, "test_case", "Login")  # no automation id: only the key forms are left ...
    b = new_item(c, project, "test_case", "B")
    cc = new_item(c, project, "test_case", "C")
    d = new_item(c, project, "test_case", "D", fields={"automation_id": "unmatched result 0"})
    for item, auto in ((b, f"{tc['key']} Login"), (cc, tc["key"])):  # ... and other cases own both of them
        c.patch(f"{p}/items/{item['key']}", {"fields": {"automation_id": auto}})
    run = _run_with(c, project, [tc, b, cc, d], {tc["key"]: ("failed", "t", 5), b["key"]: ("passed", None, 5),
                                                 cc["key"]: ("passed", None, 5), d["key"]: ("passed", None, 5)})
    res, root, got = _roundtrip_records(c, project, run["key"])
    names = {t.get("name") for t in root.iter("testcase")}
    assert "unmatched result 1" in names  # 0 is somebody's automation id, so the placeholder moved on
    assert got == {b["key"]: "passed", cc["key"]: "passed", d["key"]: "passed"}  # nothing was filed on TC b, c or d
    assert res["matched"] == 3 and res["unmatched"] == ["unmatched result 1"]


def test_maturity_view(team, project):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    stk = new_item(c, project, "stakeholder_requirement", "Monitor pressure")
    req, tc1, tc2 = _verified_setup(c, project)
    c.post(f"{p}/links", {"type": "derives_from", "source": req["key"], "target": stk["key"]})
    el = new_item(c, project, "system_element", "Sensor unit", fields={"level": "subsystem"})
    c.post(f"{p}/links", {"type": "satisfies", "source": el["key"], "target": req["key"]})
    row = c.get(f"{p}/maturity")[0]
    # Allocated but not yet released requirements -> partially specified.
    assert (row["specified"], row["realised"], row["verified"]) == ("partial", "none", "none")
    c.post(f"{p}/items/{req['key']}/transitions/submit", {})
    approve(req["key"], project, c, r)
    run = new_item(c, project, "test_run", "Run")
    recs = c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [tc1["key"], tc2["key"]]})
    for rec in recs:
        c.patch(f"{p}/test-runs/{run['key']}/records/{rec['id']}", {"result": "passed"})
    row = c.get(f"{p}/maturity")[0]
    assert (row["specified"], row["verified"], row["validated"]) == ("done", "done", "none")


def test_csv_round_trip(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    csv_text = (
        "key,type,title,description,parent,priority,derives_from\n"
        "NEW-1,stakeholder_requirement,Monitor pressure,Customer need,,must,\n"
        ",system_requirement,Measure 0-10 bar,,,should,NEW-1\n"
    )
    dry = c.post(f"{p}/import", files={"file": ("reqs.csv", io.BytesIO(csv_text.encode()), "text/csv")},
                 data={"dry_run": "true"})
    assert dry["summary"] == {"created": 2, "links": 1} and dry["applied"] is False
    assert c.get(f"{p}/items")["total"] == 0
    real = c.post(f"{p}/import", files={"file": ("reqs.csv", io.BytesIO(csv_text.encode()), "text/csv")},
                  data={"dry_run": "false"})
    assert real["applied"] is True
    items = c.get(f"{p}/items")["items"]
    sys_req = next(i for i in items if i["type_key"] == "system_requirement")
    links = c.get(f"{p}/items/{sys_req['key']}/links")
    assert links[0]["type"] == "derives_from" and links[0]["other"]["title"] == "Monitor pressure"
    exported = c.get(f"{p}/export.csv").content.decode("utf-8-sig")
    header = exported.splitlines()[0].split(",")
    assert header[:3] == ["key", "type", "title"] and "derives_from" in header
    # Update by key; errors roll back the whole import.
    upd = f"key,title,priority\n{sys_req['key']},Measure 0-16 bar,must\nXYZ-9,,\n"
    res = c.post(f"{p}/import", files={"file": ("u.csv", io.BytesIO(upd.encode()), "text/csv")},
                 data={"dry_run": "false"})
    assert res["applied"] is False and res["summary"]["error"] == 1
    assert c.get(f"{p}/items/{sys_req['key']}")["title"] == "Measure 0-10 bar"


def test_xlsx_export(team, project):
    c = team["contributor"]
    new_item(c, project, "system_requirement", "R1")
    wb = load_workbook(io.BytesIO(c.get(f"/projects/{project}/export.xlsx").content))
    rows = list(wb.active.values)
    assert rows[0][0] == "key" and rows[1][2] == "R1"


def test_reqif_export(team, project):
    c = team["contributor"]
    spec = new_item(c, project, "specification", "System spec")
    a = new_item(c, project, "system_requirement", "Measure pressure", parent=spec["key"],
                 description="Para 1\n\nPara 2")
    b = new_item(c, project, "system_requirement", "Output current", parent=spec["key"])
    stk = new_item(c, project, "stakeholder_requirement", "Need")
    c.post(f"/projects/{project}/links", {"type": "derives_from", "source": a["key"], "target": b["key"]})
    c.post(f"/projects/{project}/links", {"type": "derives_from", "source": b["key"], "target": stk["key"]})
    xml = c.get(f"/projects/{project}/items/{spec['key']}/reqif").content
    ns = {"r": "http://www.omg.org/spec/ReqIF/20110401/reqif.xsd"}
    root = ET.fromstring(xml)
    assert len(root.findall(".//r:SPEC-OBJECT", ns)) == 2
    assert len(root.findall(".//r:SPEC-RELATION", ns)) == 1  # the link leaving the spec is not exported
    assert len(root.findall(".//r:SPEC-HIERARCHY", ns)) == 2
    whole = ET.fromstring(c.get(f"/projects/{project}/reqif").content)
    assert len(whole.findall(".//r:SPEC-OBJECT", ns)) == 3


def test_archive_round_trip(team, project, admin):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    a = new_item(c, project, "system_requirement", "A")
    b = new_item(c, project, "stakeholder_requirement", "B")
    c.patch(f"{p}/items/{a['key']}", {"title": "A2"})
    c.post(f"{p}/links", {"type": "derives_from", "source": a["key"], "target": b["key"]})
    r.post(f"{p}/baselines", {"name": "BL1"})
    c.get(f"{p}/archive", expect=403)
    archive = admin.get(f"{p}/archive")
    assert archive["format"] == "almlight-project-archive" and len(archive["items"]) == 2
    raw = json.dumps(archive).encode()
    res = admin.post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(raw), "application/json")},
                     data={"key": "PXCOPY"})
    assert res["key"] == "PXCOPY"
    copied = admin.get(f"/projects/PXCOPY/items/{a['key']}")
    assert copied["title"] == "A2" and copied["version"] == "A.2"
    assert len(admin.get(f"/projects/PXCOPY/items/{a['key']}/versions")) == 2
    assert admin.get(f"/projects/PXCOPY/items/{a['key']}/links")[0]["other"]["key"] == b["key"]
    assert admin.get("/projects/PXCOPY/baselines")[0]["item_count"] == 2
    new = new_item(admin, "PXCOPY", "system_requirement", "next")
    assert new["key"] == "SYS-2"
    admin.post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(raw), "application/json")},
               data={"key": "PXCOPY"}, expect=409)
