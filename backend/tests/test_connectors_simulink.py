"""Simulink connector (the scope of Polarion's Simulink connector in R26.12): models saved by MATLAB R2026a (XML block
diagram) and R2026b (JSON block diagram) read alike, System Composer architectures, test harnesses, Stateflow,
Requirements Toolbox link and requirement sets; hostile files refused; upload import with preview, identity and the
requirements written in Simulink; model lines on Git branches with version-aware surrogates (commit, change note,
link at the commit), per-project configuration, protected workflow states, cleanup, document-branch pairing, the
element look-up, permissions and project isolation."""

import io
import json
import os
import re
import shutil
import subprocess
import uuid
import zipfile

import pytest
import simulink_fixtures as fx
from conftest import new_item

from almlight.core.config import get_settings
from almlight.core.errors import ValidationFailed
from almlight.modules.connectors import simulink as sl

P = "/projects/{}"
git_needed = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


# --- reading the files ------------------------------------------------------------------------------------------


def _shape(model):
    return {sid: (e.kind, e.name, e.path, e.parent, e.block_type, e.params, e.description, e.code)
            for sid, e in model.elements.items()}


def test_reads_r2026a_and_r2026b_models_alike():
    a = sl.read_model(fx.slx("R2026a"), "cruise_control.slx")
    b = sl.read_model(fx.slx("R2026b"), "cruise_control.slx")
    assert (a.release, b.release) == ("R2026a", "R2026b") and (a.version, b.version) == ("26.1.0.3276743",
                                                                                       "26.2.0.3386108")
    assert not a.warnings and not b.warnings and a.kind == b.kind == "model"
    assert a.description == b.description == "Adaptive cruise control: speed controller with mode logic"
    assert _shape(a) == _shape(b)  # XML block diagram (R2026a) and JSON block diagram (R2026b) give the same model
    # the blocks MATLAB generates inside a chart and the chart's note box are no model elements
    assert {sid: e.kind for sid, e in b.elements.items()} == {
        "": "Model", ":1": "Block", ":2": "Block", ":3": "Subsystem", ":5": "Chart", ":7": "Subsystem",
        ":8": "Block", ":9": "Model reference", ":5:2": "State", ":5:3": "State", ":5:6": "Transition"}
    pid = b.elements[":7"]
    assert pid.path == "cruise_control/Controller/PID" and pid.parent == ":3" and pid.depth == 2
    assert pid.description == "Proportional-integral speed controller"
    assert pid.params == {"TreatAsAtomicUnit": "on"}  # position and z-order are layout, not content
    assert b.elements[":8"].params == {"Gain": "0.5"} and b.elements[":8"].block_type == "Gain"
    assert b.elements[":9"].params == {"ModelNameDialog": "vehicle_plant", "Ports": "in 1, out 1"}
    on = b.elements[":5:3"]
    assert (on.name, on.parent, on.code) == ("On", ":5", "On\nen: active = 1;")
    assert b.elements[":5:6"].name == "[enable && speed > 30]"
    assert b.elements[":5"].block_type == "SubSystem (Chart)"
    # other releases are read, with a warning to check the preview
    old = sl.read_model(fx.slx("R2025b"), "cruise_control.slx")
    assert len(old.warnings) == 1 and "R2025b" in old.warnings[0] and _shape(old) == _shape(b)


def test_reads_architectures_harnesses_link_sets_and_requirement_sets():
    arch = sl.read_model(fx.slx("R2026a", architecture=True), "cruise_architecture.slx")
    assert arch.kind == "architecture" and arch.elements[""].kind == "Architecture"
    assert arch.elements[":3"].kind == "Component" and arch.elements[":7"].kind == "Component"
    assert arch.elements[":1"].kind == "Port" and arch.elements[":9"].kind == "Model reference"
    harness = sl.read_model(fx.harness_slx(), "cruise_control_harness.slx")
    assert harness.elements[""].kind == "Test harness" and harness.description == "Test harness of cruise_control"
    assert harness.elements[":2"].name == "Input Conversion Subsystem" and harness.elements[":3"].parent == ":2"
    links = sl.read_linkset(fx.slmx(), "cruise_control~mdl.slmx")
    assert links.model == "cruise_control" and links.release == "R2026b"  # the model comes from a Windows path
    assert [(lk.source, lk.kind, lk.domain.rsplit("_", 1)[1]) for lk in links.links] == [
        (":3", "Implement", "slreq"), (":7", "Implement", "slreq"), (":5:3", "Implement", "url"),
        (":5:6", "Verify", "slreq"), (":1", "Relate", "slreq"), (":42", "Relate", "slreq")]
    reqs = sl.read_reqset(fx.slreqx(), "CruiseReqs.slreqx")
    assert reqs.name == "CruiseReqs" and set(reqs.requirements) == {"1", "2", "3", "4"}
    hold = reqs.requirements["2"]
    assert (hold.custom_id, hold.summary, hold.rationale, hold.type_name) == (
        "CC-002", "Hold the set speed", "Comfort & fuel economy", "Functional")
    assert reqs.requirements["4"].type_name == "Container"
    assert sl.file_stem("C:\\work\\m\\cruise_control~mdl.slmx") == sl.file_stem("a/cruise_control.slx")


def _objects(data, scope="structure", name="cruise_control.slx"):
    built = sl.to_model(sl.read_model(data, name), None, {}, line="l1", branch_key="b1", source="test", scope=scope)
    return {o.ext_id: o for o in built.model.objects}


def test_layout_and_release_changes_are_no_content_changes():
    base = _objects(fx.slx("R2026b"))
    assert set(base) == {"l1/cruise_control", "l1/cruise_control:3", "l1/cruise_control:5", "l1/cruise_control:7",
                         "l1/cruise_control:9"}  # structure: model, subsystems, chart, model reference
    digest = {k: o.digest() for k, o in base.items()}
    assert {k: o.digest() for k, o in _objects(fx.slx("R2026a")).items()} == digest  # saved again in R2026a
    assert {k: o.digest() for k, o in _objects(fx.slx(pid_position="[400, 40, 520, 140]")).items()} == digest
    changed = _objects(fx.slx(pid_description="PI controller with anti-windup"))
    assert [k for k in base if changed[k].digest() != digest[k]] == ["l1/cruise_control:7"]
    every = _objects(fx.slx(), scope="all")
    assert len(every) == 11 and every["l1/cruise_control:8"].fields["Block type"] == "Gain"
    gain_changed = _objects(fx.slx(kp="0.8"), scope="all")
    assert [k for k in every if gain_changed[k].digest() != every[k].digest()] == ["l1/cruise_control:8"]
    pid = base["l1/cruise_control:7"]
    assert pid.fields == {"Level": "module", "Block type": "SubSystem", "Simulink path": "cruise_control/Controller/PID",
                          "SID": "cruise_control:7", "Model": "cruise_control"}
    assert pid.ref_data["navigate"] == ("http://127.0.0.1:31415/matlab/feval/rmiobjnavigate?arguments="
                                        "[%22cruise_control%22,%22:7%22]")
    assert "Open in Simulink" in pid.text and "<td>TreatAsAtomicUnit</td>" in pid.text
    with pytest.raises(ValidationFailed, match="Unknown scope"):
        _objects(fx.slx(), scope="everything")


def test_simulink_ids_name_items_only_when_the_project_has_them():
    reqs = {"CruiseReqs": sl.read_reqset(fx.slreqx(key="SYS-1"), "CruiseReqs.slreqx")}
    links = sl.read_linkset(fx.slmx(url_key="SYS-2"), "cruise_control~mdl.slmx")
    assert sl.key_candidates(links, reqs) == {"SYS-1", "SYS-2", "CC-002", "CC-003"}  # CC-00x look like keys
    built = sl.to_model(sl.read_model(fx.slx(), "cruise_control.slx"), links, reqs, line="l1", branch_key="b1",
                        source="test", known_keys={"SYS-1"})
    assert {(r.kind, r.target) for r in built.model.relations if r.kind != "part of"} == {
        ("Implement", "key:SYS-1"), ("Implement", "b1/req/CruiseReqs:2"), ("Relate", "b1/req/CruiseReqs:3")}
    assert built.unresolved == ["SYS-2", "CruiseReqs:99"]  # an unknown key in a URL is reported as the key
    assert {o.name for o in built.model.objects if o.kind.startswith("Requirement")} == {
        "Hold the set speed", "Read the vehicle speed", "Cruise control"}
    hold = next(o for o in built.model.objects if o.name == "Hold the set speed")
    assert hold.fields == {"ID": "CC-002", "Rationale": "Comfort & fuel economy"} and hold.path == ["CruiseReqs"]
    assert hold.text.startswith("<p") and "within 2 km/h" in hold.text and "DOCTYPE" not in hold.text


def _part(parts, name, data):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in {**parts, name: data}.items():
            z.writestr(n, d)
    return buf.getvalue()


def test_refuses_files_that_are_no_readable_models():
    core = fx._core("application/vnd.mathworks.simulink.model", "Simulink Model", "R2026b")
    bomb = _part(core, "simulink/blockDiagram.json", b"{" + b" " * 30_000_000 + b"}")
    entity = _part(core, "simulink/blockdiagram.xml",
                   '<?xml version="1.0"?>\n<!DOCTYPE m [<!ENTITY x "xx">]>\n<ModelInformation>&x;</ModelInformation>')
    project = _part(fx._core("application/vnd.mathworks.simulink.project", "Project", "R2026b"), "x.xml", "<x/>")
    for data, name, message in [
            (b'Model {\n  Name "cruise"\n}\n', "cruise.mdl", "Text models (.mdl)"),
            (b"not a package", "cruise.slx", "is not a Simulink file"),
            (b"PK\x03\x04broken", "cruise.slx", "cannot be read"),
            (fx.slreqx(), "CruiseReqs.slx", "requirement set or link set"),
            (project, "project.slx", "is not a Simulink model"),
            (_part(core, "simulink/other.xml", "<x/>"), "empty.slx", "has no block diagram"),
            (entity, "entity.slx", "XML declaration that is not allowed"),
            (bomb, "bomb.slx", "unreasonable size")]:
        with pytest.raises(ValidationFailed, match=re.escape(message)):
            sl.read_model(data, name)
    with pytest.raises(ValidationFailed, match="not a Requirements Toolbox link set"):
        sl.read_linkset(fx.slx(), "cruise_control.slmx")
    with pytest.raises(ValidationFailed, match="not a Requirements Toolbox requirement set"):
        sl.read_reqset(fx.slmx(), "CruiseReqs.slreqx")


# --- upload -----------------------------------------------------------------------------------------------------


def _upload(api, project, files, expect=200, headers=None, **form):
    body = {k: (json.dumps(v) if isinstance(v, dict) else str(v).lower() if isinstance(v, bool) else v)
            for k, v in form.items()}
    return api.post(f"/projects/{project}/connectors/simulink/import", json=None, expect=expect, headers=headers,
                    files=[("files", (n, d, "application/octet-stream")) for n, d in files], data=body)


def _items(api, project, **params):
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return {i["title"]: i for i in api.get(f"/projects/{project}/items?limit=200&{qs}")["items"]}


def _links(api, project, key):
    return {(lk["type"], lk["direction"], lk["other"]["title"])
            for lk in api.get(f"/projects/{project}/items/{key}/links")}


def test_upload_preview_identity_links_and_simulink_requirements(team, project):
    c, v = team["contributor"], team["viewer"]
    keep = new_item(c, project, "system_requirement", "Keep the set speed")["key"]
    modes = new_item(c, project, "system_requirement", "Switch the cruise modes")["key"]
    files = [("cruise_control.slx", fx.slx()), ("cruise_control~mdl.slmx", fx.slmx(url_key=modes)),
             ("CruiseReqs.slreqx", fx.slreqx(key=keep))]
    _upload(v, project, files, expect=403)
    assert {x["key"] for x in c.get("/connectors")} >= {"simulink"}
    preview = _upload(c, project, files)
    assert preview["dry_run"] and not preview["applied"] and preview["release"] == "R2026b"
    kinds = {t["kind"]: t for t in preview["analysis"]["types"]}
    assert kinds["Subsystem"]["mapped"] == "system_element" and kinds["Requirement"]["mapped"] == "system_requirement"
    assert kinds["Requirement heading"]["mapped"] is None
    rels = {r["kind"]: r["mapped"] for r in preview["analysis"]["relations"]}
    assert rels == {"part of": "contains:reverse", "Implement": "satisfies", "Relate": "relates_to"}
    assert preview["summary"]["created"] == 10 and preview["summary"]["skipped"] == 1, preview["summary"]
    assert preview["unresolved"] == ["CruiseReqs:99"]
    assert any("cruise_control:42, which is not in the model" in w for w in preview["warnings"])
    assert c.get(f"/projects/{project}/items?type=system_element")["total"] == 0  # the preview saved nothing
    result = _upload(c, project, files, dry_run=False)
    assert result["applied"] and result["summary"]["created"] == 10 and result["summary"]["links"] == 11, result
    elements = _items(c, project, type="system_element")
    assert set(elements) == {"cruise_control", "Controller", "ModeLogic", "PID", "Plant", "speed", "On",
                             "[enable && speed > 30]"}  # structure, plus the blocks and states with links
    controller = c.get(f"/projects/{project}/items/{elements['Controller']['key']}")
    assert controller["fields"]["level"] == "subsystem" and elements["cruise_control"]["fields"]["level"] == "system"
    assert "cruise_control:3" in controller["description"] and "127.0.0.1:31415" in controller["description"]
    assert ("satisfies", "outgoing", "Keep the set speed") in _links(c, project, elements["Controller"]["key"])
    assert ("satisfies", "outgoing", "Switch the cruise modes") in _links(c, project, elements["On"]["key"])
    assert ("contains", "outgoing", "PID") in _links(c, project, elements["Controller"]["key"])
    # the transition "verifies" nothing: the requirement it names is not in the set
    assert not any(t == "verifies" for t, _, _ in _links(c, project, elements["[enable && speed > 30]"]["key"]))
    # requirements written in Simulink become requirements here, headings are left out
    reqs = _items(c, project, type="system_requirement")
    assert set(reqs) == {"Keep the set speed", "Switch the cruise modes", "Hold the set speed",
                         "Read the vehicle speed"}
    hold = c.get(f"/projects/{project}/items/{reqs['Hold the set speed']['key']}")
    assert "within 2 km/h" in hold["description"] and "<!DOCTYPE" not in hold["description"]
    assert hold["fields"]["rationale"] == "Comfort & fuel economy"
    assert ("satisfies", "incoming", "PID") in _links(c, project, hold["key"])
    ref = c.get(f"/projects/{project}/items/{elements['PID']['key']}/external-refs")[0]
    assert ref["system"] == "simulink" and ref["external_id"] == "file-cruise_control/cruise_control:7"
    assert ref["data"]["sid"] == "cruise_control:7" and ref["data"]["release"] == "R2026b"
    assert ref["data"]["navigate"].startswith("http://127.0.0.1:31415/matlab/feval/rmiobjnavigate?")
    # the same model saved in R2026a: same elements, nothing to update
    again = _upload(c, project, [("cruise_control.slx", fx.slx("R2026a")), *files[1:]], dry_run=False)
    assert again["summary"]["created"] == 0 and again["summary"]["updated"] == 0
    assert again["summary"]["unchanged"] == 10 and again["summary"]["links"] == 0, again["summary"]
    # a changed controller and a changed requirement text update just those two
    changed = _upload(c, project, [("cruise_control.slx", fx.slx(pid_description="PI controller, anti-windup")),
                                   files[1], ("CruiseReqs.slreqx", fx.slreqx(key=keep, hold_text="Within 1 km/h."))],
                      dry_run=False)
    assert changed["summary"]["updated"] == 2 and changed["summary"]["unchanged"] == 8, changed["summary"]
    versions = c.get(f"/projects/{project}/items/{elements['PID']['key']}/versions")
    assert versions[0]["change_note"] == "Simulink import (cruise_control.slx)"
    # another mapping: the old model link goes; the new one is refused by the template and not recorded as the model's
    speed = elements["speed"]["key"]
    assert len(_ref(c, project, speed)["data"]["links"]) == 1
    remapped = _upload(c, project, files, dry_run=False, mapping={"relations": {"Relate": "verifies"}})
    assert remapped["summary"]["links_removed"] == 1 and remapped["summary"]["links"] == 0, remapped["summary"]
    assert any(w.startswith(f"Relate {speed} → ") and "not imported" in w for w in remapped["warnings"])
    assert _ref(c, project, speed)["data"]["links"] == []
    assert not [lk for lk in c.get(f"/projects/{project}/items/{speed}/links") if lk["direction"] == "outgoing"]
    # what is uploaded is explained when it does not fit
    for bad, message in [([files[1], files[2]], "exactly one model"),
                         ([files[0], ("other.slx", fx.slx())], "exactly one model"),
                         ([("cruise.mdl", b"Model {\n}\n")], "Text models"),
                         ([("cruise_control.slx", b"")], "empty")]:
        err = _upload(c, project, bad, expect=422)
        assert message in err["error"]["message"], (bad, err)
    err = _upload(c, project, files, mapping={"types": {"Bogus": "system_element"}}, expect=422)
    assert "Unknown Simulink element kind" in err["error"]["message"]
    other = _upload(c, project, [files[0], ("x~mdl.slmx", fx.slmx(model="other_model"))])
    assert any("does not belong to cruise_control" in w for w in other["warnings"])


# --- model lines in Git -----------------------------------------------------------------------------------------


def _git(path, *args):
    env = {"PATH": os.environ["PATH"], "HOME": str(path), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "Carla", "GIT_AUTHOR_EMAIL": "carla@example.com",
           "GIT_COMMITTER_NAME": "Carla", "GIT_COMMITTER_EMAIL": "carla@example.com"}
    return subprocess.run(["git", *args], cwd=path, env=env, check=True, capture_output=True).stdout.decode().strip()


def _commit(path, files, message):
    for name, data in files.items():
        if data is None:
            (path / name).unlink()
            continue
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", message)
    return _git(path, "rev-parse", "HEAD")


def _model_files(req_key, url_key, **slx):
    """The model and its link set next to each other, the requirement set in another folder (found by name)."""
    return {"models/cruise_control.slx": fx.slx(**slx), "models/cruise_control~mdl.slmx": fx.slmx(url_key=url_key),
            "requirements/CruiseReqs.slreqx": fx.slreqx(key=req_key)}


def _model_repo(req_key, url_key):
    path = get_settings().local_repos_dir / f"sl-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    sha = _commit(path, _model_files(req_key, url_key, release="R2026a"), "Cruise control model")
    return path, sha


def _connect(m, project, path, name="cruise"):
    return m.post(f"/projects/{project}/repositories", {"name": name, "url": str(path)}, expect=201)


def _sync(api, project, line, expect=200, headers=None, **body):
    return api.post(f"/projects/{project}/connectors/simulink/lines/{line}/sync", body, expect=expect,
                    headers=headers)


def _ref(api, project, key):
    return next(r for r in api.get(f"/projects/{project}/items/{key}/external-refs") if r["system"] == "simulink")


@git_needed
def test_model_line_configuration_and_version_aware_sync(team, project):
    c, m, v = team["contributor"], team["manager"], team["viewer"]
    p = P.format(project)
    keep = new_item(c, project, "system_requirement", "Keep the set speed")["key"]
    modes = new_item(c, project, "system_requirement", "Switch the cruise modes")["key"]
    path, first = _model_repo(keep, modes)
    repo = _connect(m, project, path)
    settings_url = f"{p}/connectors/simulink/settings"
    empty = v.get(settings_url)
    assert not empty["configured"] and empty["releases"] == ["R2026a", "R2026b"] and empty["scope"] == "structure"
    assert {"key": "frozen", "label": "Frozen"} in empty["states"] and "Chart" in empty["kinds"]
    line = {"name": "Cruise main", "repository_id": repo["id"], "path": "models/cruise_control.slx", "branch": "main"}
    # configuration is the manager's, and validated as a whole
    c.put(settings_url, {"lines": [line]}, expect=403)
    for bad, status, message in [
            ({"lines": [{**line, "path": "models/cruise_control.txt"}]}, 422, ".slx"),
            ({"lines": [{**line, "path": "../outside.slx"}]}, 422, None),
            ({"lines": [{**line, "repository_id": str(uuid.uuid4())}]}, 404, None),
            ({"lines": [{**line, "branch": "bad branch"}]}, 422, "not a valid branch"),
            ({"lines": [line, {**line, "name": "cruise MAIN"}]}, 422, "Two model lines"),
            ({"lines": [{**line, "document_branch_id": str(uuid.uuid4())}]}, 404, "Document branch"),
            ({"lines": [line], "protected_states": ["sealed"]}, 422, "Unknown workflow state"),
            ({"lines": [line], "scope": "everything"}, 422, "Unknown scope"),
            ({"lines": [line], "mapping": {"types": {"Subsystem": "no_such_type"}}}, 422, "Unknown item type"),
            ({"lines": [line], "mapping": {"relations": {"Implement": "no_such_link"}}}, 422, "Unknown link type"),
            ({"lines": [{**line, "token": "x"}]}, 422, None)]:
        err = m.put(settings_url, bad, expect=status)
        assert message is None or message in err["error"]["message"], (bad, err)
    cfg = m.put(settings_url, {"lines": [line], "protected_states": ["released"]})
    assert cfg["configured"] and cfg["lines"][0]["repository"] == "cruise" and cfg["protected_states"] == ["released"]
    line_id = cfg["lines"][0]["id"]
    # a dry run by default; reading needs a contributor
    _sync(v, project, line_id, expect=403)
    _sync(c, project, "nope1234", expect=404)
    preview = _sync(c, project, line_id)
    assert preview["dry_run"] and not preview["applied"] and preview["commit"] == first
    assert preview["branch"] == "main" and preview["release"] == "R2026a" and preview["summary"]["created"] == 10
    assert c.get(f"{p}/items?type=system_element")["total"] == 0
    done = _sync(c, project, line_id, dry_run=False)
    assert done["applied"] and done["summary"]["created"] == 10 and done["summary"]["links"] == 11, done
    assert done["unresolved"] == ["CruiseReqs:99"]
    elements = _items(c, project, type="system_element")
    pid, controller = elements["PID"]["key"], elements["Controller"]["key"]
    # the surrogate records the commit it was read at and links to the model file at that commit
    ref = _ref(c, project, pid)
    assert ref["data"]["seen"] == first and ref["data"]["changed_in"] == first and ref["data"]["branch"] == "main"
    assert ref["data"]["path"] == "models/cruise_control.slx" and ref["data"]["release"] == "R2026a"
    assert ref["url"] == f"/p/{project}/code?repo={repo['id']}&tab=files&path=models/cruise_control.slx&ref={first}"
    note = c.get(f"{p}/items/{pid}/versions")[0]["change_note"]
    assert note == f"Simulink import (models/cruise_control.slx @ main {first[:10]})"
    last = v.get(settings_url)["lines"][0]["last"]
    assert last["commit"] == first and last["created"] == 10 and last["by"] == "carla"
    # the next commit changes the controller only (and saves the model in R2026b)
    second = _commit(path, {"models/cruise_control.slx": fx.slx("R2026b", pid_description="PI with anti-windup")},
                     "Anti-windup")
    stale = _sync(c, project, line_id)
    assert stale["commit"] == first  # without fetching, the mirror still has the old head
    update = _sync(c, project, line_id, dry_run=False, fetch=True)
    assert update["commit"] == second and update["summary"]["updated"] == 1 and update["summary"]["unchanged"] == 9
    ref = _ref(c, project, pid)
    assert ref["data"]["seen"] == second and ref["data"]["changed_in"] == second and ref["url"].endswith(second)
    ctrl = _ref(c, project, controller)
    assert ctrl["data"]["seen"] == second and ctrl["data"]["changed_in"] == first and ctrl["url"].endswith(first)
    assert ctrl["data"]["release"] == "R2026b"
    assert c.get(f"{p}/items/{pid}/versions")[0]["change_note"].endswith(f"@ main {second[:10]})")
    # look-up of an element's surrogate, for MATLAB scripts and CI
    found = v.get(f"{p}/connectors/simulink/elements?sid=cruise_control:7")
    assert [(f["key"], f["branch"], f["commit"], f["changed_in"]) for f in found] == [(pid, "main", second, second)]
    assert found[0]["navigate"].endswith("[%22cruise_control%22,%22:7%22]")
    assert v.get(f"{p}/connectors/simulink/elements?sid=cruise_control:7&branch=release") == []
    assert v.get(f"{p}/connectors/simulink/elements?sid=2") == []  # requirement surrogates are no elements
    v.get(f"{p}/connectors/simulink/elements?sid=", expect=422)
    # a model path that is not on the branch is explained
    m.put(settings_url, {"lines": [{**line, "id": line_id}, {**line, "name": "Gone", "path": "models/gone.slx"}]})
    gone_id = v.get(settings_url)["lines"][1]["id"]
    assert v.get(settings_url)["lines"][0]["last"]["commit"] == second  # kept when the lines are saved again
    err = _sync(c, project, gone_id, expect=422)
    assert "models/gone.slx does not exist on main" in err["error"]["message"]


@git_needed
def test_branch_lines_protected_states_link_removal_and_cleanup(team, project):
    c, m = team["contributor"], team["manager"]
    p = P.format(project)
    keep = new_item(c, project, "system_requirement", "Keep the set speed")["key"]
    modes = new_item(c, project, "system_requirement", "Switch the cruise modes")["key"]
    manual = new_item(c, project, "system_requirement", "Limit the throttle")["key"]
    path, first = _model_repo(keep, modes)
    _git(path, "checkout", "-q", "-b", "feature/diagnostics")
    feature = _commit(path, {"models/cruise_control.slx": fx.slx(extra_subsystem=True)}, "Diagnostics")
    _git(path, "checkout", "-q", "main")
    repo = _connect(m, project, path)
    base = {"repository_id": repo["id"], "path": "models/cruise_control.slx"}
    cfg = m.put(f"{p}/connectors/simulink/settings", {
        "lines": [{**base, "name": "main"}, {**base, "name": "diagnostics", "branch": "feature/diagnostics"}],
        "protected_states": ["frozen"]})
    main_id, diag_id = (ln["id"] for ln in cfg["lines"])
    assert cfg["lines"][0]["branch"] is None  # the repository's default branch
    assert _sync(c, project, main_id, dry_run=False)["summary"]["created"] == 10
    # each branch is a line with surrogates of its own
    diag = _sync(c, project, diag_id, dry_run=False)
    assert diag["branch"] == "feature/diagnostics" and diag["commit"] == feature
    assert diag["summary"]["created"] == 11 and diag["summary"]["unchanged"] == 0, diag["summary"]
    found = c.get(f"{p}/connectors/simulink/elements?sid=cruise_control:7")
    assert [f["branch"] for f in found] == ["feature/diagnostics", "main"] and found[0]["key"] != found[1]["key"]
    on_main = {f["branch"]: f["key"] for f in found}["main"]
    controller = next(f["key"] for f in c.get(f"{p}/connectors/simulink/elements?sid=cruise_control:3&branch=main"))
    c.post(f"{p}/links", {"type": "satisfies", "source": controller, "target": manual})  # a link made in Ariadne
    # PID on main is frozen for review: protected, so a sync neither updates nor re-links it
    c.post(f"{p}/items/{on_main}/transitions/freeze", {})
    before = c.get(f"{p}/items/{on_main}")["version_no"]
    _commit(path, {"models/cruise_control.slx": fx.slx(pid_description="Gain-scheduled PI"),
                   "models/cruise_control~mdl.slmx": fx.slmx(url_key=modes, controller_link=False)},
            "Controller rework; the controller no longer implements the requirement")
    third = _sync(c, project, main_id, dry_run=False, fetch=True)
    assert third["summary"]["protected"] == 1 and third["summary"]["updated"] == 0, third["summary"]
    assert any(f"{on_main} is in the protected state 'Frozen' — not updated" == w for w in third["warnings"])
    assert c.get(f"{p}/items/{on_main}")["version_no"] == before
    assert third["summary"]["links_removed"] == 1  # Controller → "Keep the set speed" left the model
    links = _links(c, project, controller)
    assert ("satisfies", "outgoing", "Keep the set speed") not in links
    assert ("satisfies", "outgoing", "Limit the throttle") in links  # made in Ariadne: kept
    # PID leaves the model: marked, not deleted, without the cleanup option …
    _commit(path, {"models/cruise_control.slx": fx.slx(pid=False)}, "PID moved to a library")
    fourth = _sync(c, project, main_id, dry_run=False, fetch=True)
    assert fourth["summary"]["removed"] == 1 and not fourth["cleanup"]
    assert any("1 element(s) are no longer in the model" in w for w in fourth["warnings"])
    assert _ref(c, project, on_main)["status"] == "removed"
    assert c.get(f"{p}/connectors/simulink/elements?sid=cruise_control:7&branch=main")[0]["removed"]
    # … and with it a protected item is kept all the same
    kept = _sync(c, project, main_id, dry_run=False, cleanup=True)
    assert kept["summary"]["removed"] == 1 and any("protected or released — kept" in w for w in kept["warnings"])
    c.get(f"{p}/items/{on_main}")
    # on the feature branch, Diagnostics goes and is deleted by the cleanup; main is untouched
    diag_key = next(f["key"] for f in c.get(f"{p}/connectors/simulink/elements?sid=cruise_control:11"))
    _git(path, "checkout", "-q", "feature/diagnostics")
    _commit(path, {"models/cruise_control.slx": fx.slx()}, "Diagnostics dropped")
    _git(path, "checkout", "-q", "main")
    preview = _sync(c, project, diag_id, fetch=True, cleanup=True)
    assert preview["summary"]["removed"] == 1 and not preview["applied"]
    c.get(f"{p}/items/{diag_key}")  # the preview deleted nothing
    cleaned = _sync(c, project, diag_id, dry_run=False, cleanup=True)
    assert cleaned["summary"]["removed"] == 1 and cleaned["summary"]["unchanged"] == 10, cleaned["summary"]
    c.get(f"{p}/items/{diag_key}", expect=404)
    assert c.get(f"{p}/items/{on_main}")["lifecycle"]["state"] == "frozen"


@git_needed
def test_document_branch_pairing_and_project_isolation(team, project, admin, make_user):
    c, m = team["contributor"], team["manager"]
    p = P.format(project)
    spec = new_item(c, project, "specification", "Cruise control spec")
    keep = new_item(c, project, "system_requirement", "Keep the set speed", parent=spec["key"])["key"]
    variant = c.post(f"{p}/items/{spec['key']}/branch", {"name": "Variant ACC"}, expect=201)
    tree = c.get(f"{p}/items/{variant['branch_root']}/tree")
    copy = tree["children"][0]
    assert copy["title"] == "Keep the set speed" and copy["key"] != keep
    # another project: its own items, repository and settings
    admin.post("/projects", {"key": "QX", "name": "Other product", "template": "systems_engineering"})
    other, _ = make_user("manager", "QX", "olga")
    stranger = new_item(other, "QX", "stakeholder_requirement", "Only in QX")["key"]
    path, _sha = _model_repo(keep, stranger)  # a key of QX: no item of PX
    repo = _connect(m, project, path)
    other_repo = _connect(other, "QX", path, name="theirs")
    line = {"name": "ACC", "repository_id": repo["id"], "path": "models/cruise_control.slx",
            "document_branch_id": variant["id"]}
    err = m.put(f"{p}/connectors/simulink/settings", {"lines": [{**line, "repository_id": other_repo["id"]}]},
                expect=404)
    assert "not found" in err["error"]["message"].lower()
    cfg = m.put(f"{p}/connectors/simulink/settings", {"lines": [line]})
    assert cfg["lines"][0]["document_branch"] == "Variant ACC"
    result = _sync(c, project, cfg["lines"][0]["id"], dry_run=False)
    assert stranger in result["unresolved"] and c.get(f"{p}/items/{stranger}", expect=404)
    controller = next(f["key"] for f in c.get(f"{p}/connectors/simulink/elements?sid=cruise_control:3"))
    links = {(lk["type"], lk["other"]["key"]) for lk in c.get(f"{p}/items/{controller}/links")}
    assert ("satisfies", copy["key"]) in links and ("satisfies", keep) not in links  # the branch copy
    # QX sees nothing of it, and PX's people cannot reach QX's connector
    assert other.get("/projects/QX/connectors/simulink/elements?sid=cruise_control:3") == []
    assert not other.get("/projects/QX/connectors/simulink/settings")["configured"]
    c.get("/projects/QX/connectors/simulink/settings", expect=(403, 404))
    other.post(f"{p}/connectors/simulink/lines/{cfg['lines'][0]['id']}/sync", {}, expect=(403, 404))
    other_line = other.put("/projects/QX/connectors/simulink/settings", {"lines": [
        {"name": "theirs", "repository_id": other_repo["id"], "path": "models/cruise_control.slx"}]})["lines"][0]
    _sync(c, project, other_line["id"], expect=404)  # a line id of another project


@git_needed
def test_requirement_sets_missing_from_the_repository_are_reported(team, project):
    c, m = team["contributor"], team["manager"]
    p = P.format(project)
    keep = new_item(c, project, "system_requirement", "Keep the set speed")["key"]
    path = get_settings().local_repos_dir / f"sl-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _commit(path, {"models/cruise_control.slx": fx.slx(), "models/cruise_control~mdl.slmx": fx.slmx(url_key=keep)},
            "Model without its requirement set")
    repo = _connect(m, project, path)
    cfg = m.put(f"{p}/connectors/simulink/settings", {"lines": [
        {"name": "main", "repository_id": repo["id"], "path": "models/cruise_control.slx"}], "scope": "linked"})
    result = _sync(c, project, cfg["lines"][0]["id"], headers={"Accept-Language": "de"})
    assert any("CruiseReqs.slreqx" in w and "Repository" in w for w in result["warnings"]), result["warnings"]
    # linked scope: the model and the five linked elements; the links to the missing set are unresolved
    assert result["summary"]["created"] == 6 and result["unresolved"] == ["CruiseReqs:1", "CruiseReqs:2",
                                                                          "CruiseReqs:3", "CruiseReqs:99"], result
