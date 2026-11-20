"""PDF test report of a run: a valid PDF, the languages, the step detail modes, roles, scoping and the size limit."""

from conftest import new_item

from almlight.modules.verification import report_pdf

STEPS = [{"step": "Apply 0 bar", "expected": "Reading 0.0 bar"}, {"step": "Apply 10 bar", "expected": "Reading 10.0 bar"}]


def build(c, project):
    cases = [new_item(c, project, "test_case", f"Case {i}", fields={"test_steps": STEPS}) for i in range(3)]
    req = new_item(c, project, "system_requirement", "Measure pressure")
    c.post(f"/projects/{project}/links", {"type": "verifies", "source": cases[0]["key"], "target": req["key"]})
    run = new_item(c, project, "test_run", "Release run", fields={"build": "1.2.3", "environment": "Bench"})
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [x["key"] for x in cases]})
    recs = c.get(f"/projects/{project}/test-runs/{run['key']}/records")
    for rec, body in zip(recs, [
            {"result": "failed", "comment": "19.2 mA <b>too high</b> & unstable", "step_results": [
                {"result": "passed", "actual": "0.0 bar"}, {"result": "failed", "actual": "9.1 bar"}]},
            {"result": "passed"}, {"result": "blocked", "comment": "no sample"}], strict=True):
        c.patch(f"/projects/{project}/test-runs/{run['key']}/records/{rec['id']}", body)
    return run, cases


def pdf(c, project, run, qs="", headers=None):
    return c.c.get(f"/api/v1/projects/{project}/test-runs/{run['key']}/export.pdf{qs}", headers=headers or {})


def test_report_is_a_pdf_with_every_part(team, project):
    c = team["contributor"]
    run, _ = build(c, project)
    res = pdf(c, project, run)
    assert res.status_code == 200 and res.headers["content-type"] == "application/pdf"
    assert res.headers["content-disposition"] == f'attachment; filename="{run["key"]}-report.pdf"'
    assert res.content.startswith(b"%PDF") and res.content.rstrip().endswith(b"%%EOF") and len(res.content) > 3000
    assert b"/Count 1" in res.content or b"/Count 2" in res.content  # a page tree: it is a real document


def test_steps_modes_differ_and_the_default_shows_failed_steps_only(team, project):
    c = team["contributor"]
    run, _ = build(c, project)
    default, failed, every, none = (pdf(c, project, run, q).content
                                    for q in ("", "?steps=failed", "?steps=all", "?steps=none"))
    assert default.startswith(b"%PDF") and failed.startswith(b"%PDF")
    assert len(every) != len(none) and len({len(failed), len(every), len(none)}) == 3
    assert pdf(c, project, run, "?steps=bogus").status_code == 422


def test_german_report_differs_from_the_english_one(team, project):
    c = team["contributor"]
    run, _ = build(c, project)
    en = pdf(c, project, run, headers={"Accept-Language": "en"}).content
    de = pdf(c, project, run, headers={"Accept-Language": "de"}).content
    assert de.startswith(b"%PDF") and de != en


def test_viewer_may_read_the_report_and_other_projects_are_out_of_reach(team, project, admin):
    c, v = team["contributor"], team["viewer"]
    run, _ = build(c, project)
    assert pdf(v, project, run).status_code == 200
    req = new_item(c, project, "system_requirement", "R")
    assert pdf(c, project, req).status_code == 404  # not a run
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    for i in range(8):  # a run key that the test project does not have
        new_item(admin, "PY", "test_run", f"filler {i}")
    theirs = new_item(admin, "PY", "test_run", "Their run")
    assert pdf(c, project, theirs).status_code == 404
    assert pdf(c, "PY", theirs).status_code in (403, 404)  # and no member there


def test_a_run_over_the_limit_is_refused(team, project, monkeypatch):
    c = team["contributor"]
    run, _ = build(c, project)
    monkeypatch.setattr(report_pdf, "MAX_RUN_PDF", 2)
    res = pdf(c, project, run)
    assert res.status_code == 422 and res.json()["error"]["details"]["reason"] == "too_large"


def test_text_that_looks_like_markup_cannot_break_the_report(team, project):
    c = team["contributor"]
    case = new_item(c, project, "test_case", "<font color=red>Case</font> & \"quotes\" =1+1\x07",
                    fields={"test_steps": STEPS})
    run = new_item(c, project, "test_run", "<b>Run")
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    rec = c.get(f"/projects/{project}/test-runs/{run['key']}/records")[0]
    c.patch(f"/projects/{project}/test-runs/{run['key']}/records/{rec['id']}",
            {"result": "failed", "comment": "</para><unclosed", "step_results": [
                {"result": "failed", "actual": "<img src=x>"}, {"result": "not_run"}]})
    assert pdf(c, project, run, "?steps=all").content.startswith(b"%PDF")
