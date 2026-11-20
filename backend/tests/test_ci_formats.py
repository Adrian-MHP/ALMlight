"""CI result formats (docs/09 section 9.3): detection, per-format mapping, the shared importer, preview, refusals.

The fixtures in ``tests/fixtures/ci/`` are hand-written and generic: every file reports the same four tests (full scale
passed, current loop failed, offset skipped, one unmapped), each in the idiom of its tool.
"""
import io
import json
from pathlib import Path

import pytest
from conftest import new_item
from sqlalchemy import func, select

from almlight.core.errors import ValidationFailed
from almlight.modules.audit.models import AuditEntry
from almlight.modules.items.models import Item
from almlight.modules.verification.ci import detect_format, parse_report
from almlight.modules.verification.ci.xmlsafe import peek_root_tag

FIXTURES = Path(__file__).parent / "fixtures" / "ci"
MB = 1024 * 1024

# (fixture file, format the report names, format value a caller sends, automation id of the first test case)
FILES = [
    ("junit.xml", "junit", "junit", "sensor.range.full_scale"),
    ("testng.xml", "testng", "testng", "sensor.range.full_scale"),
    ("nunit3.xml", "nunit3", "nunit", "Sensor.Range.FullScale"),
    ("nunit26.xml", "nunit2", "nunit", "Sensor.Range.FullScale"),
    ("xunit.xml", "xunit", "xunit", "Sensor.Range.FullScale"),
    ("vstest.trx", "trx", "trx", "Sensor.Range.FullScale"),
    ("robot.xml", "robot", "robot", "Sensor.Range.Full Scale"),
    ("cucumber.json", "cucumber", "cucumber", "Sensor.Full scale"),
    ("behave.json", "behave", "behave", "Sensor.Full scale"),
]
IDS = [f[0] for f in FILES]
IGNORED = {"testng": {"setup_teardown": 2}, "cucumber": {"background": 1}}


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def ci(c, project, content: bytes, fmt: str | None = None, *, name: str = "results", expect=(200, 201), **data):
    if fmt is not None:
        data["format"] = fmt
    return c.post(f"/projects/{project}/test-runs/import-ci", expect=expect, data=data,
                  files={"file": (name, io.BytesIO(content), "application/octet-stream")})


def reason(res: dict) -> str:
    return res["error"]["details"]["reason"]


def make_cases(c, project, auto_id: str):
    tcs = (new_item(c, project, "test_case", "Full-scale", fields={"automation_id": auto_id}),
           new_item(c, project, "test_case", "Current loop"), new_item(c, project, "test_case", "Offset"))
    assert [t["key"] for t in tcs] == ["TC-1", "TC-2", "TC-3"]  # the fixtures name TC-2 and TC-3
    return tcs


def records(c, project, run_key: str) -> dict[str, dict]:
    return {r["test_case"]: r for r in c.get(f"/projects/{project}/test-runs/{run_key}/records")}


# --- detection and parsing (no database) --------------------------------------------------------------------------

@pytest.mark.parametrize(("name", "report_format", "_fmt", "_auto"), FILES, ids=IDS)
def test_detection_and_parse_every_fixture(name, report_format, _fmt, _auto):
    content = fixture(name)
    report = parse_report(content)  # auto
    assert report.format == report_format and len(report.cases) == 4
    assert detect_format(content) == _fmt
    assert [c.result for c in report.cases] == ["passed", "failed", "skipped", "passed"]
    assert [c.duration_ms for c in report.cases][:2] == [120, 300]
    assert "19.2 mA" in report.cases[1].message
    assert report.ignored == IGNORED.get(report_format, {})
    assert parse_report(content, _fmt).format == report_format  # naming the format changes nothing


def test_peek_root_tag_reads_only_the_start_tag():
    assert peek_root_tag(b'<?xml version="1.0"?><a:root xmlns:a="urn:x"><child/>') == "root"  # not even well-formed
    assert peek_root_tag(b"<!-- note --><testsuites><oops") == "testsuites"


def test_detection_with_bom_and_whitespace():
    assert parse_report(b"\xef\xbb\xbf" + fixture("junit.xml")).format == "junit"
    assert parse_report(b"  \n" + fixture("cucumber.json")).format == "cucumber"
    assert detect_format(b"hello") is None and detect_format(b"") is None and detect_format(b"<x/>") is None


def junit_doc(*cases: str) -> bytes:
    return f'<testsuite name="s">{"".join(cases)}</testsuite>'.encode()


def results(content: bytes, fmt: str = "auto") -> list[str]:
    return [c.result for c in parse_report(content, fmt).cases]


def test_junit_result_values():
    doc = junit_doc(
        '<testcase classname="c" name="a"/>',
        '<testcase classname="c" name="b"><failure message="m"/></testcase>',
        '<testcase classname="c" name="c"><error message="boom"/></testcase>',
        '<testcase classname="c" name="d"><error type="blocked" message="rig"/></testcase>',
        '<testcase classname="c" name="e"><skipped message="no rig"/></testcase>',
        '<testcase classname="c" name="f"><skipped type="not_run" message="not run"/></testcase>')
    report = parse_report(doc)
    assert [c.result for c in report.cases] == ["passed", "failed", "failed", "blocked", "skipped", "not_run"]
    assert [c.message for c in report.cases] == [None, "m", "boom", "rig", "no rig", None]
    assert report.cases[5].duration_ms is None  # a not-run record has no duration


def test_testng_result_values_and_config_methods():
    def method(status, name, extra=""):
        return f'<test-method status="{status}" name="{name}" duration-ms="5"{extra}/>'
    doc = ('<testng-results><suite><test><class name="k">' + method("PASS", "a") + method("FAIL", "b")
           + method("SKIP", "c") + method("PASS", "d", ' is-config="true"') + method("FAIL", "e", ' is-config="true"')
           + method("ODD", "f") + '</class></test></suite></testng-results>').encode()
    report = parse_report(doc)
    assert [c.result for c in report.cases] == ["passed", "failed", "skipped", "not_run"]
    assert [c.name for c in report.cases] == ["a", "b", "c", "f"] and report.cases[0].classname == "k"
    assert report.ignored == {"setup_teardown": 2}


def test_testng_message_falls_back_to_the_exception_class():
    doc = (b'<testng-results><suite><test><class name="k"><test-method status="FAIL" name="a">'
           b'<exception class="java.lang.IllegalStateException"/></test-method></class></test></suite></testng-results>')
    assert parse_report(doc).cases[0].message == "java.lang.IllegalStateException"


def nunit3_doc(*cases: str) -> bytes:
    return f'<test-run><test-suite name="a">{"".join(cases)}</test-suite></test-run>'.encode()


def nunit3_case(result: str, label: str = "", body: str = "", full: str = "N.C.t") -> str:
    lab = f' label="{label}"' if label else ""
    cls, _, method = full.rpartition(".")
    return (f'<test-case name="{method}" fullname="{full}" methodname="{method}" classname="{cls}" '
            f'result="{result}"{lab} duration="0.5">{body}</test-case>')


def test_nunit3_result_values():
    doc = nunit3_doc(
        nunit3_case("Passed"),
        nunit3_case("Failed", body="<failure><message>bad</message></failure>"),
        nunit3_case("Failed", "Invalid", "<failure><message>setup broke</message></failure>"),
        nunit3_case("Failed", "Cancelled"),
        nunit3_case("Failed", "Error"),
        nunit3_case("Skipped"),
        nunit3_case("Skipped", "Ignored", "<reason><message>later</message></reason>"),
        nunit3_case("Skipped", "Explicit"),
        nunit3_case("Inconclusive"),
        nunit3_case("Warning", body="<assertions><assertion result=\"Warning\"><message>close</message></assertion></assertions>"))
    report = parse_report(doc)
    assert [c.result for c in report.cases] == ["passed", "failed", "blocked", "blocked", "failed", "skipped",
                                                "skipped", "skipped", "not_run", "passed"]
    assert report.cases[1].message == "bad" and report.cases[2].message == "setup broke"
    assert report.cases[6].message == "later" and report.cases[9].message == "close"  # the warning is the comment
    assert report.cases[0].duration_ms == 500 and report.cases[0].classname == "N.C" and report.cases[0].name == "t"
    assert report.cases[0].ids == ("N.C.t", "t")


def test_nunit26_result_values_and_name_split():
    def case(name, result, executed="True", body=""):
        return f'<test-case name="{name}" executed="{executed}" result="{result}" time="1.5">{body}</test-case>'
    doc = ('<test-results><test-suite><results>' + case("N.C.a", "Success") + case("N.C.b", "Failure")
           + case("N.C.c", "Error") + case("N.C.d", "NotRunnable", "False") + case("N.C.e", "Cancelled", "False")
           + case("N.C.f", "Inconclusive") + case("N.C.g", "Ignored", "False", "<reason><message>r</message></reason>")
           + case("N.C.h", "Skipped", "False") + case("N.C.i", "Success", "False")
           + case("N.C.m(1.5,2)", "Success") + case("Bare", "Success")
           + '</results></test-suite></test-results>').encode()
    report = parse_report(doc)
    assert report.format == "nunit2"
    assert [c.result for c in report.cases] == ["passed", "failed", "failed", "blocked", "blocked", "not_run",
                                                "skipped", "skipped", "skipped", "passed", "passed"]
    assert (report.cases[0].classname, report.cases[0].name, report.cases[0].duration_ms) == ("N.C", "a", 1500)
    assert report.cases[6].message == "r"
    assert (report.cases[9].classname, report.cases[9].name) == ("N.C", "m(1.5,2)")  # dots in arguments do not count
    assert (report.cases[10].classname, report.cases[10].name) == ("", "Bare")


def test_nunit3_and_26_are_told_apart_and_both_accepted_as_nunit():
    assert parse_report(fixture("nunit3.xml")).format == "nunit3"
    assert parse_report(fixture("nunit26.xml")).format == "nunit2"
    assert parse_report(fixture("nunit26.xml"), "nunit").format == "nunit2"
    assert parse_report(fixture("nunit3.xml"), "nunit").format == "nunit3"


def test_nunit3_properties_of_the_outermost_suite():
    report = parse_report(fixture("nunit3.xml"))
    assert report.properties == {"build": "2.1.0", "environment": "Rig"}


def test_xunit_result_values():
    def test(result, body=""):
        return f'<test name="N.C.m" type="N.C" method="m" time="0.25" result="{result}">{body}</test>'
    doc = ('<assembly><collection>' + test("Pass") + test("Fail", "<failure><message>bad</message></failure>")
           + test("Skip", "<reason>later</reason>") + test("Weird") + '</collection></assembly>').encode()
    report = parse_report(doc)
    assert report.format == "xunit"
    assert [c.result for c in report.cases] == ["passed", "failed", "skipped", "not_run"]  # no "blocked" in this format
    assert [c.message for c in report.cases] == [None, "bad", "later", None]
    assert report.cases[0].duration_ms == 250 and report.cases[0].classname == "N.C"


TRX_OUTCOMES = {
    "Passed": "passed", "PassedButRunAborted": "passed", "Completed": "passed",
    "Failed": "failed", "Error": "failed", "Timeout": "failed",
    "Aborted": "blocked", "Disconnected": "blocked", "NotRunnable": "blocked",
    "NotExecuted": "skipped",
    "Inconclusive": "not_run", "Pending": "not_run", "InProgress": "not_run", "Warning": "not_run",
}


@pytest.mark.parametrize("namespace", ["http://microsoft.com/schemas/VisualStudio/TeamTest/2010",
                                       "http://microsoft.com/schemas/VisualStudio/TeamTest/2006"])
def test_trx_outcomes_and_namespaces(namespace):
    rows = "".join(f'<UnitTestResult testId="id{i}" testName="t{i}" outcome="{o}" duration="00:00:01.5000000"/>'
                   for i, o in enumerate(TRX_OUTCOMES))
    defs = "".join(f'<UnitTest id="id{i}" name="m{i}"><TestMethod className="N.C, asm, Version=1.0" name="m{i}"/>'
                   '</UnitTest>' for i in range(len(TRX_OUTCOMES)))
    doc = (f'<TestRun xmlns="{namespace}"><Results>{rows}</Results><TestDefinitions>{defs}</TestDefinitions>'
           '</TestRun>').encode()
    report = parse_report(doc)
    assert report.format == "trx"
    assert [c.result for c in report.cases] == list(TRX_OUTCOMES.values())
    assert (report.cases[0].classname, report.cases[0].name, report.cases[0].duration_ms) == ("N.C", "m0", 1500)


def test_trx_duration_forms_and_fallbacks():
    doc = (b'<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Results>'
           b'<UnitTestResult testId="x" testName="Orphan" outcome="Passed" duration="1.02:03:04.5"/>'
           b'<UnitTestResult testId="y" testName="Odd" outcome="Passed" duration="soon"/>'
           b'</Results></TestRun>')
    a, b = parse_report(doc).cases
    assert (a.classname, a.name, a.duration_ms) == ("", "Orphan", 93_784_500)  # no TestDefinition: the result's name
    assert b.duration_ms is None
    # without the Visual Studio namespace the file is not recognised by itself, but it is readable when named
    bare = b'<TestRun><Results><UnitTestResult testName="t" outcome="Passed"/></Results></TestRun>'
    assert detect_format(bare) is None and parse_report(bare, "trx").cases[0].name == "t"


def test_robot_nested_suites_tags_and_statistics():
    doc = (b'<robot><suite name="A"><suite name="B"><suite name="C"><test name="Deep Test">'
           b'<tags><tag>smoke</tag><tag>TC-9</tag></tags><status status="NOT RUN" elapsed="0.5"/></test></suite>'
           b'<test name="Mid"><status status="PASS" elapsed="1.5"/></test></suite>'
           b'<metadata><item name="Environment">bench</item><item name="Owner">me</item></metadata></suite>'
           b'<statistics><suite><stat name="A" id="s1">A</stat></suite></statistics></robot>')
    report = parse_report(doc)
    deep, mid = report.cases
    assert (deep.classname, deep.name, deep.hints, deep.result) == ("A.B.C", "Deep Test", ("smoke", "TC-9"), "not_run")
    assert (mid.classname, mid.name, mid.duration_ms) == ("A.B", "Mid", 1500)
    assert report.properties == {"environment": "bench"}  # the statistics "suite" must not wipe the metadata


def test_robot_result_values_old_timestamps_and_messages():
    def test(status, text="", extra=""):
        return f'<test name="t-{status}"><status status="{status}" {extra}>{text}</status></test>'
    doc = ('<robot><suite name="S">' + test("PASS", extra='starttime="20260101 10:00:00.000" endtime="20260101 10:00:02.250"')
           + test("FAIL", "bad") + test("SKIP", "later") + test("NOT RUN") + test("ODD")
           + '<test name="no-status"/></suite></robot>').encode()
    cases = parse_report(doc).cases
    assert [c.result for c in cases] == ["passed", "failed", "skipped", "not_run", "not_run", "not_run"]
    assert [c.message for c in cases][:3] == [None, "bad", "later"]
    assert cases[0].duration_ms == 2250


def test_robot_keywords_may_nest_deeply_but_not_beyond_the_cap():
    def doc(depth: int) -> bytes:
        return (b'<robot><suite name="S"><test name="T">' + b"<kw>" * depth + b"</kw>" * depth
                + b'<status status="PASS"/></test></suite></robot>')
    assert parse_report(doc(90)).cases[0].result == "passed"
    with pytest.raises(ValidationFailed) as exc:
        parse_report(doc(150))
    assert exc.value.details["reason"] == "xml_too_complex"


def cucumber_doc(*scenarios: dict, feature_tags=(), uri=True, tag_style="dict") -> bytes:
    tags = [{"name": t} if tag_style == "dict" else t for t in feature_tags]
    feature = {"name": "F", "tags": tags, "elements": list(scenarios)}
    feature.update({"uri": "f.feature"} if uri else {"location": "f.feature:1"})
    return json.dumps([feature]).encode()


def scenario(name: str, *steps: tuple, tags=(), **extra) -> dict:
    return {"type": "scenario", "name": name, "tags": [{"name": t} for t in tags], **extra,
            "steps": [{"result": ({"status": s[0], **({"duration": s[1]} if len(s) > 1 else {})}
                                  | ({"error_message": s[2]} if len(s) > 2 else {}))} for s in steps]}


CUCUMBER_CASES = [
    ([("passed",)], "passed"), ([("passed",), ("failed",), ("skipped",)], "failed"), ([("ambiguous",)], "failed"),
    ([("undefined",)], "blocked"), ([("passed",), ("pending",)], "blocked"), ([("failed",), ("undefined",)], "failed"),
    ([("skipped",), ("skipped",)], "skipped"), ([("passed",), ("skipped",)], "passed"), ([], "not_run"),
]


@pytest.mark.parametrize(("steps", "expected"), CUCUMBER_CASES)
def test_cucumber_scenario_result_from_its_steps(steps, expected):
    assert results(cucumber_doc(scenario("s", *steps))) == [expected]


def test_cucumber_durations_are_nanoseconds_and_behave_seconds():
    steps = [("passed", 1_500_000_000), ("passed", 500_000_000)]
    assert parse_report(cucumber_doc(scenario("s", *steps))).cases[0].duration_ms == 2000
    behave = cucumber_doc(scenario("s", ("passed", 1.5), ("passed", 0.5)), uri=False)
    report = parse_report(behave)
    assert report.format == "behave" and report.cases[0].duration_ms == 2000
    assert parse_report(cucumber_doc(scenario("s", ("passed",)))).cases[0].duration_ms is None  # unknown stays unknown
    with pytest.raises(ValidationFailed) as exc:  # seconds read as nanoseconds would be wrong: the shapes are told apart
        parse_report(behave, "cucumber")
    assert reason_of(exc) == "format_mismatch"


def reason_of(exc) -> str:
    return exc.value.details["reason"]


def test_cucumber_tags_backgrounds_outlines_and_messages():
    doc = cucumber_doc(
        {"type": "background", "name": "", "steps": []},
        scenario("Outline", ("passed", 1_000_000), tags=["@TC-5", "@slow"]),
        scenario("Outline", ("failed", 1_000_000, "first error"), ("failed", 0, "second error"), tags=["@TC-5"]),
        scenario("Plain", ("passed",)), feature_tags=["@feature", "@TC-7"])
    report = parse_report(doc)
    assert report.ignored == {"background": 1} and len(report.cases) == 3
    assert report.cases[0].hints == ("TC-5", "slow", "feature", "TC-7")  # scenario tags first, @ removed, no repeats
    assert report.cases[1].message == "first error"
    assert report.cases[2].message is None


def test_behave_tags_are_plain_strings_and_error_messages_lists():
    doc = json.dumps([{"name": "F", "location": "f:1", "tags": ["TC-1"], "elements": [
        {"type": "scenario", "name": "s", "tags": ["TC-2"], "status": "failed", "steps": [
            {"result": {"status": "failed", "duration": 0.25, "error_message": ["Assertion Failed:", "x != y"]}}]},
        {"type": "scenario", "name": "never run", "status": "untested", "steps": [{"name": "no result key"}]},
        {"type": "scenario", "name": "dry", "status": "skipped"}]}]).encode()
    report = parse_report(doc)
    assert report.format == "behave"
    assert [c.result for c in report.cases] == ["failed", "not_run", "skipped"]  # without step results: the scenario's
    assert report.cases[0].message == "Assertion Failed:\nx != y" and report.cases[0].hints == ("TC-2", "TC-1")
    assert report.cases[0].duration_ms == 250


def test_messages_are_cut_and_control_characters_removed():
    long = "x" * 3000
    assert len(parse_report(junit_doc(f'<testcase name="a"><failure message="{long}"/></testcase>')).cases[0].message) == 2000
    assert len(parse_report(nunit3_doc(nunit3_case("Failed", body=f"<failure><message>{long}</message></failure>"))
                            ).cases[0].message) == 2000
    doc = cucumber_doc(scenario("na\x00me\x01", ("failed", 0, "bad\x00 \x1bthing")))
    case = parse_report(doc).cases[0]
    assert case.name == "name" and case.message == "bad thing"
    assert len(parse_report(cucumber_doc(scenario("s", ("failed", 0, long)))).cases[0].message) == 2000


def test_durations_beyond_float_range_are_unknown_not_a_crash():
    doc = cucumber_doc(scenario("s", ("passed", 10**400), ("passed", 5)), scenario("t", ("passed", 1e308), ("passed", 1e308)))
    assert [c.duration_ms for c in parse_report(doc).cases] == [0, None]  # the huge integer is skipped; 5 ns is 0 ms


def test_durations_out_of_range_are_unknown():
    doc = junit_doc('<testcase name="a" time="-1"/>', '<testcase name="b" time="NaN"/>',
                    '<testcase name="c" time="99999999999"/>', '<testcase name="d" time="1e999"/>',
                    '<testcase name="e" time="2147483.647"/>')
    assert [c.duration_ms for c in parse_report(doc).cases] == [None, None, None, None, 2_147_483_647]


# --- the importer behind every format ----------------------------------------------------------------------------

@pytest.mark.parametrize(("name", "report_format", "fmt", "auto_id"), FILES, ids=IDS)
@pytest.mark.parametrize("named", [False, True], ids=["auto", "named"])
def test_import_ci_every_format(team, project, name, report_format, fmt, auto_id, named):
    c = team["contributor"]
    make_cases(c, project, auto_id)
    res = ci(c, project, fixture(name), fmt if named else None, name=name)
    assert res["dry_run"] is False and res["format"] == report_format and res["state"] == "completed"
    assert (res["cases"], res["matched"], res["unmatched_total"]) == (4, 3, 1)
    assert res["summary"] == {"passed": 1, "failed": 1, "skipped": 1} and res["ambiguous"] == [] and res["preview"] is None
    assert len(res["unmatched"]) == 1 and "nmapped" in res["unmatched"][0]
    assert res["ignored"] == IGNORED.get(report_format, {})
    recs = records(c, project, res["run"])
    assert {k: r["result"] for k, r in recs.items()} == {"TC-1": "passed", "TC-2": "failed", "TC-3": "skipped"}
    assert (recs["TC-1"]["duration_ms"], recs["TC-2"]["duration_ms"]) == (120, 300)
    assert "19.2 mA" in recs["TC-2"]["comment"]


@pytest.mark.parametrize("name", ["junit.xml", "nunit3.xml", "robot.xml"])
def test_import_ci_adopts_build_and_environment(team, project, name):
    c = team["contributor"]
    auto = next(f[3] for f in FILES if f[0] == name)
    make_cases(c, project, auto)
    res = ci(c, project, fixture(name))
    run = c.get(f"/projects/{project}/items/{res['run']}")
    assert (run["fields"]["build"], run["fields"]["environment"], run["title"]) == ("2.1.0", "Rig", "CI run 2.1.0")
    own = ci(c, project, fixture(name), build="9", environment="Lab", title="Mine")  # the form always wins
    run = c.get(f"/projects/{project}/items/{own['run']}")
    assert (run["fields"]["build"], run["fields"]["environment"], run["title"]) == ("9", "Lab", "Mine")
    # a format without properties takes nothing from the file
    bare = ci(c, project, fixture("vstest.trx"))
    assert "build" not in c.get(f"/projects/{project}/items/{bare['run']}")["fields"]


def test_import_ci_matches_by_key_in_tags_traits_and_fullname(team, project):
    c = team["contributor"]
    make_cases(c, project, "no.such.id")
    # xunit: a trait value; robot / cucumber: a tag; none of the names carries a key
    # (xunit: TC-2 is in a method name, TC-3 only in the trait; robot and cucumber: both only in the tags)
    for name in ("xunit.xml", "robot.xml", "cucumber.json"):
        res = ci(c, project, fixture(name))
        assert set(records(c, project, res["run"])) == {"TC-2", "TC-3"}, name
    # NUnit: the full name (with parameters) is an automation id of its own
    pc = new_item(c, project, "test_case", "Parametrised", fields={"automation_id": "Sensor.Range.FullScale(1,2)"})
    doc = nunit3_doc('<test-case name="FullScale(1,2)" fullname="Sensor.Range.FullScale(1,2)" methodname="FullScale" '
                     'classname="Sensor.Range" result="Passed" duration="0.1"/>')
    res = ci(c, project, doc)
    assert list(records(c, project, res["run"])) == [pc["key"]]


def test_import_ci_merges_repeats_by_severity(team, project):
    c = team["contributor"]
    make_cases(c, project, "k.a")
    doc = ('<testng-results><suite><test><class name="k">'
           '<test-method status="PASS" name="a" duration-ms="1"/><test-method status="SKIP" name="a" duration-ms="2"/>'
           '<test-method status="FAIL" name="a" duration-ms="3"><exception class="E"><message>bad</message></exception>'
           '</test-method><test-method status="PASS" name="a" duration-ms="4"/></class></test></suite></testng-results>')
    res = ci(c, project, doc.encode())
    assert res["matched"] == 1 and res["summary"] == {"failed": 1}
    rec = records(c, project, res["run"])["TC-1"]
    assert (rec["result"], rec["comment"], rec["duration_ms"]) == ("failed", "bad", 3)
    # not run never displaces a verdict, and a run that still has a not-run record is not completed
    res = ci(c, project, nunit3_doc(nunit3_case("Passed", full="k.a"), nunit3_case("Inconclusive", full="k.a")))
    assert res["summary"] == {"passed": 1} and res["state"] == "completed"
    only_open = ci(c, project, nunit3_doc(nunit3_case("Inconclusive", full="k.a")))
    assert only_open["summary"] == {"not_run": 1} and only_open["state"] != "completed"


def test_import_ci_dry_run_writes_nothing(team, project, db):
    c = team["contributor"]
    make_cases(c, project, "sensor.range.full_scale")
    runs = select(func.count()).select_from(Item).where(Item.type_key == "test_run")
    audit = select(func.count()).select_from(AuditEntry)
    before = (db.scalar(runs), db.scalar(audit))
    res = ci(c, project, fixture("junit.xml"), dry_run="true")
    assert res["dry_run"] is True and res["run"] is None and res["state"] is None and res["format"] == "junit"
    assert (res["cases"], res["matched"], res["unmatched_total"]) == (4, 3, 1)
    assert res["summary"] == {"passed": 1, "failed": 1, "skipped": 1}
    assert res["preview"] == [{"name": "sensor.range.full_scale", "test_case": "TC-1", "result": "passed"},
                              {"name": "sensor.output.test_TC-2_current_loop", "test_case": "TC-2", "result": "failed"},
                              {"name": "sensor.output.test_TC-3_offset", "test_case": "TC-3", "result": "skipped"}]
    assert res["unmatched"] == ["sensor.other.test_unmapped"]
    db.rollback()  # a fresh look
    assert (db.scalar(runs), db.scalar(audit)) == before
    assert c.get(f"/projects/{project}/test-runs")["total"] == 0
    # the preview validates like the import: a bad title or a field value the import would refuse is refused here too
    ci(c, project, fixture("junit.xml"), dry_run="true", title="x" * 600, expect=422)
    # default is to import; the explicit false does too
    assert ci(c, project, fixture("junit.xml"))["run"] and ci(c, project, fixture("junit.xml"), dry_run="false")["run"]
    db.rollback()
    assert db.scalar(runs) == before[0] + 2


def test_import_ci_reports_are_capped(team, project):
    c = team["contributor"]
    table = "type,title,automation_id\n" + "".join(f"test_case,Case {i},c.n{i}\n" for i in range(520))
    c.post(f"/projects/{project}/import", data={"dry_run": "false"},
           files={"file": ("cases.csv", io.BytesIO(table.encode()), "text/csv")})
    cases ="".join(f'<testcase classname="c" name="n{i}"/>' for i in range(520))
    cases += "".join(f'<testcase classname="u" name="n{i}_{"x" * 300}"/>' for i in range(1100))
    res = ci(c, project, junit_doc(cases), dry_run="true")
    assert res["matched"] == 520 and len(res["preview"]) == 500  # the preview lists 500, the count is complete
    assert res["unmatched_total"] == 1100 and len(res["unmatched"]) == 1000
    assert all(len(u) <= 200 for u in res["unmatched"])


def test_import_ci_audit_entry_names_the_format(team, project, db):
    c = team["contributor"]
    make_cases(c, project, "k.a")
    ci(c, project, fixture("testng.xml"))
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "testrun.imported")).one()
    assert entry.details["format"] == "testng" and entry.details["ignored"] == {"setup_teardown": 2}
    assert entry.details["unmatched_total"] == 2 and entry.actor_name
    run = db.scalars(select(Item).where(Item.type_key == "test_run")).one()
    assert entry.entity_id == str(run.id)


def test_import_ci_change_note_names_the_format(team, project):
    c = team["contributor"]
    make_cases(c, project, "k.a")
    res = ci(c, project, fixture("nunit3.xml"))
    versions = c.get(f"/projects/{project}/items/{res['run']}/versions")
    notes = [v.get("change_note") for v in versions]
    assert "Imported from NUnit XML" in notes


def test_import_ci_other_projects_keys_do_not_match(team, project, admin):
    c = team["contributor"]
    admin.post("/projects", {"key": "QX", "name": "Other", "template": "systems_engineering"})
    for title, fields in (("Full scale", {"automation_id": "sensor.range.full_scale"}), ("Loop", {}), ("Offset", {})):
        new_item(admin, "QX", "test_case", title, fields=fields)  # QX has TC-1..TC-3 and the automation id
    res = ci(c, project, fixture("junit.xml"))  # PX has none of them
    assert res["matched"] == 0 and res["unmatched_total"] == 4 and res["summary"] == {}
    assert admin.get("/projects/QX/test-runs")["total"] == 0
    ci(c, "QX", fixture("junit.xml"), expect=404)  # a project the user is not in: not revealed


def test_format_value_forms_and_utf16(team, project):
    c = team["contributor"]
    make_cases(c, project, "sensor.range.full_scale")
    assert ci(c, project, fixture("junit.xml"), "JUnit", dry_run="true")["format"] == "junit"  # case-insensitive
    assert ci(c, project, fixture("junit.xml"), "", dry_run="true")["format"] == "junit"  # empty = auto
    utf16 = fixture("junit.xml").decode().replace('encoding="UTF-8"', 'encoding="UTF-16"').encode("utf-16")
    res = ci(c, project, utf16, dry_run="true")
    assert res["format"] == "junit" and res["matched"] == 3


def test_import_ci_roles(team, project, anon):
    ci(team["viewer"], project, fixture("junit.xml"), expect=403)
    ci(team["viewer"], project, fixture("junit.xml"), dry_run="true", expect=403)
    ci(anon, project, fixture("junit.xml"), expect=401)
    ci(team["reviewer"], project, fixture("junit.xml"))  # reviewers and above may import, like contributors


def test_import_ci_null_bytes_in_a_json_report_do_not_break_the_import(team, project):
    c = team["contributor"]
    make_cases(c, project, "k.a")
    doc = cucumber_doc(scenario("Cur\u0000rent TC-2", ("failed", 0, "ba\u0000d")))
    res = ci(c, project, doc)
    assert records(c, project, res["run"])["TC-2"]["comment"] == "bad"


# --- the legacy endpoint stays as it was ------------------------------------------------------------------------------

def test_import_junit_golden_response(team, project):
    c = team["contributor"]
    tc1 = new_item(c, project, "test_case", "Full-scale", fields={"automation_id": "sensor.range.test_full_scale"})
    new_item(c, project, "test_case", "Current loop")
    legacy = (b'<testsuites><testsuite name="sensor"><testcase classname="sensor.range" name="test_full_scale" '
              b'time="0.12"/><testcase classname="sensor.output" name="test_TC-2_current_loop" time="0.30">'
              b'<failure message="expected 20.0 mA, got 19.2 mA">assert</failure></testcase>'
              b'<testcase classname="sensor.other" name="test_unmapped" time="0.01"/></testsuite></testsuites>')
    res = c.post(f"/projects/{project}/test-runs/import-junit", data={"build": "1.4.2", "environment": "CI"},
                 files={"file": ("results.xml", io.BytesIO(legacy), "text/xml")})
    assert res == {"run": "TR-1", "state": "completed", "matched": 2, "unmatched": ["sensor.other.test_unmapped"],
                   "summary": {"passed": 1, "failed": 1}, "ambiguous": [], "unmatched_total": 1}
    assert list(res) == ["run", "state", "matched", "unmatched", "summary", "ambiguous", "unmatched_total"]
    assert tc1
    # and its refusals keep their text
    bad = c.post(f"/projects/{project}/test-runs/import-junit", expect=422,
                 files={"file": ("x.xml", io.BytesIO(b"<not-xml"), "text/xml")})
    assert bad["error"]["message"].startswith("Not a valid JUnit XML file: ")
    empty = c.post(f"/projects/{project}/test-runs/import-junit", expect=422,
                   files={"file": ("x.xml", io.BytesIO(b"<testsuite/>"), "text/xml")})
    assert empty["error"]["message"] == "The JUnit file contains no <testcase> elements"
    big = c.post(f"/projects/{project}/test-runs/import-junit", expect=422,
                 files={"file": ("x.xml", io.BytesIO(b"<a>" + b"x" * (21 * MB)), "text/xml")})
    assert big["error"]["message"] == "JUnit file too large"


def test_import_junit_is_not_format_detecting(team, project):
    """The legacy endpoint reads JUnit and nothing else: a TestNG file has no <testcase> in it."""
    c = team["contributor"]
    res = c.post(f"/projects/{project}/test-runs/import-junit", expect=422,
                 files={"file": ("x.xml", io.BytesIO(fixture("testng.xml")), "text/xml")})
    assert res["error"]["message"] == "The JUnit file contains no <testcase> elements"


# --- refusals ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("name", "wrong"), [
    ("nunit3.xml", "junit"), ("junit.xml", "testng"), ("testng.xml", "nunit"), ("xunit.xml", "trx"),
    ("vstest.trx", "xunit"), ("robot.xml", "junit"), ("cucumber.json", "behave"), ("behave.json", "cucumber"),
    ("cucumber.json", "robot"), ("junit.xml", "cucumber"),
])
def test_format_mismatch(team, project, name, wrong):
    c = team["contributor"]
    res = ci(c, project, fixture(name), wrong, expect=422)
    assert reason(res) == "format_mismatch" and f"'{wrong}'" in res["error"]["message"]


@pytest.mark.parametrize("content", [b"<foo><testcase name='a'/></foo>", b"just text", b"", b'{"a": 1}', b"[1, 2]",
                                     b"<TestRun/>", b"\x00\x01\x02", b"<testrun/>"])
def test_unknown_format(team, project, content):
    res = ci(team["contributor"], project, content, expect=422)
    assert reason(res) == "unknown_format" and "junit" in res["error"]["message"] and "behave" in res["error"]["message"]
    assert "cucumber" in res["error"]["details"]["supported"]


def test_unknown_format_value(team, project):
    res = ci(team["contributor"], project, fixture("junit.xml"), "excel", expect=422)
    assert reason(res) == "unknown_format" and "'excel'" in res["error"]["message"]


@pytest.mark.parametrize(("content", "fmt", "message"), [
    (b"<not-xml", "junit", "Not a valid JUnit XML file: "),
    (b"<foo/>", "testng", "Not a valid TestNG XML file: "),
    (b"<foo/>", "nunit", "Not a valid NUnit XML file: "),
    (b"{}", "xunit", "Not a valid xUnit.net XML file: "),
    (b"<a/>", "trx", "Not a valid VSTest TRX file: "),
    (b"<foo/>", "robot", "Not a valid Robot Framework output.xml file: "),
    (b"{}", "cucumber", "Not a valid Cucumber JSON file: "),
    (b"<a/>", "behave", "Not a valid behave JSON file: "),
    (b"[{]", "cucumber", "Not a valid Cucumber JSON file: "),
])
def test_named_format_the_file_cannot_be_read_as(team, project, content, fmt, message):
    res = ci(team["contributor"], project, content, fmt, expect=422)
    assert reason(res) == f"not_{fmt}" and res["error"]["message"].startswith(message)


@pytest.mark.parametrize(("content", "fmt"), [
    (junit_doc(), "junit"), (b"<testng-results><suite/></testng-results>", "testng"),
    (b"<test-run/>", "nunit"), (b"<test-results/>", "nunit"), (b"<assemblies/>", "xunit"),
    (b'<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"/>', "trx"),
    (b"<robot><suite name='s'/></robot>", "robot"), (b"[]", "cucumber"),
    (b'[{"uri": "f", "elements": [{"type": "background", "steps": []}]}]', "cucumber"),
    (b'[{"location": "f", "elements": []}]', "behave"),
])
def test_no_cases(team, project, content, fmt):
    c = team["contributor"]
    res = ci(c, project, content, fmt, expect=422)  # named
    assert reason(res) == "no_cases" and "contains no" in res["error"]["message"]
    res = ci(c, project, content, expect=422)  # detected; an empty "[]" is not recognisable as anything
    assert reason(res) == ("unknown_format" if content == b"[]" else "no_cases")


# --- hostile files ----------------------------------------------------------------------------------------------------

BOMB = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [
 <!ENTITY lol "lol">
 <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
 <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
 <!ENTITY lol4 "&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;">
]>
<testsuite><testcase name="&lol4;" classname="c"/></testsuite>"""
EXTERNAL = b"""<?xml version="1.0"?>
<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///etc/hostname">]>
<testsuite><testcase name="&secret;" classname="c"/></testsuite>"""


@pytest.mark.parametrize("fmt", [None, "junit"])
@pytest.mark.parametrize("bomb", [BOMB, EXTERNAL], ids=["entity_bomb", "external_entity"])
def test_entities_are_refused_in_every_format(team, project, bomb, fmt):
    c = team["contributor"]
    res = ci(c, project, bomb, fmt, expect=422)
    assert reason(res) == ("not_xml" if fmt is None else "not_junit") and "Forbidden" in res["error"]["message"]
    # the same through the legacy endpoint, with its own text
    legacy = c.post(f"/projects/{project}/test-runs/import-junit", expect=422,
                    files={"file": ("x.xml", io.BytesIO(bomb), "text/xml")})
    assert legacy["error"]["message"].startswith("Not a valid JUnit XML file: ")
    for other in ("testng", "nunit", "xunit", "trx", "robot"):  # every parser reads through the same guard
        assert reason(ci(c, project, bomb, other, expect=422)) == f"not_{other}"


def test_external_entity_content_never_reaches_the_report(team, project):
    c = team["contributor"]
    host = Path("/etc/hostname").read_text().strip() if Path("/etc/hostname").exists() else "-no-host-"
    res = ci(c, project, EXTERNAL, "junit", expect=422)
    assert host not in json.dumps(res)


@pytest.mark.parametrize("fmt", [None, "junit"])
def test_xml_with_too_many_elements(team, project, fmt):
    c = team["contributor"]
    huge = b"<testsuite>" + b"<a/>" * 600_000 + b"</testsuite>"
    assert len(huge) < 20 * MB
    res = ci(c, project, huge, fmt, expect=422)
    assert reason(res) == "xml_too_complex" and "too complex" in res["error"]["message"]
    legacy = c.post(f"/projects/{project}/test-runs/import-junit", expect=422,  # JUnit is hardened, too
                    files={"file": ("x.xml", io.BytesIO(huge), "text/xml")})
    assert reason(legacy) == "xml_too_complex"


@pytest.mark.parametrize("fmt", [None, "junit", "robot"])
def test_xml_nested_too_deeply(team, project, fmt):
    deep = b"<testsuite>" + b"<a>" * 200 + b"</a>" * 200 + b"</testsuite>"
    if fmt == "robot":
        deep = b"<robot>" + b"<suite>" * 200 + b"</suite>" * 200 + b"</robot>"
    res = ci(team["contributor"], project, deep, fmt, expect=422)
    assert reason(res) == "xml_too_complex"
    ok = b"<testsuite>" + b"<a>" * 50 + b"</a>" * 50 + b'<testcase name="t"/></testsuite>'
    assert ci(team["contributor"], project, ok, "junit", dry_run="true")["cases"] == 1


def test_file_over_20_mb(team, project):
    c = team["contributor"]
    for fmt in (None, "cucumber"):
        res = ci(c, project, b"<testsuite>" + b" " * (21 * MB) + b"</testsuite>", fmt, expect=422)
        assert reason(res) == "file_too_large" and res["error"]["message"] == "Result file too large"
    just = junit_doc('<testcase name="t"/>').replace(b"<testsuite", b"<!--" + b"x" * (19 * MB) + b"--><testsuite")
    assert ci(c, project, just, dry_run="true")["cases"] == 1  # below the cap is fine


def test_json_nan_and_infinity_are_refused(team, project):
    c = team["contributor"]
    for constant in ("NaN", "Infinity", "-Infinity"):
        doc = ('[{"uri": "f", "name": "F", "elements": [{"type": "scenario", "name": "s", "steps": '
               f'[{{"result": {{"status": "passed", "duration": {constant}}}}}]}}]}}]').encode()
        for fmt in (None, "cucumber"):
            res = ci(c, project, doc, fmt, expect=422)
            assert reason(res) in ("not_json", "not_cucumber") and "not a JSON value" in res["error"]["message"]


def test_deeply_nested_json_is_refused_not_crashed(team, project):
    c = team["contributor"]
    for fmt in (None, "cucumber", "behave"):
        res = ci(c, project, b"[" * 100_000 + b"]" * 100_000, fmt, expect=422)
        assert reason(res) in ("not_json", "not_cucumber", "not_behave") and "nested too deeply" in res["error"]["message"]
    res = ci(c, project, b'{"a":' * 50_000 + b"1" + b"}" * 50_000, expect=422)
    assert reason(res) == "not_json"


def test_json_with_too_many_containers(team, project):
    huge = b"[" + b"[]," * 1_100_000 + b"[]]"
    res = ci(team["contributor"], project, huge, expect=422)
    assert reason(res) == "json_too_complex"
    assert reason(ci(team["contributor"], project, huge, "cucumber", expect=422)) == "json_too_complex"


def test_json_huge_integers_are_refused(team, project):
    doc = b'[{"uri": "f", "elements": [{"type": "scenario", "name": "s", "steps": [{"result": {"status": "passed", "duration": ' + b"9" * 5000 + b"}}]}]}]"
    res = ci(team["contributor"], project, doc, expect=422)
    assert reason(res) == "not_json"


def test_malformed_but_wellformed_json_shapes_do_not_crash(team, project):
    c = team["contributor"]
    weird = [
        [{"uri": "f", "elements": "nope"}], [{"uri": "f", "elements": [1, "x", None]}],
        [{"uri": "f", "elements": [{"type": "scenario", "name": None, "steps": "x", "tags": "TC-1"}]}],
        [{"uri": "f", "elements": [{"type": "scenario", "steps": [None, 3, {"result": 5}, {"result": {"status": None}}]}]}],
        [1, 2], [None],
    ]
    for doc in weird:
        res = ci(c, project, json.dumps(doc).encode(), "cucumber", expect=(200, 422))
        assert "error" in res or res["cases"] >= 1
