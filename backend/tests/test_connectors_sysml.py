"""The SysML v2 connector over real HTTP, against the stub server of ``compose.test.yaml`` (e2e/sysml_stub.py).

The stub serves a recording of a SysON server (``tests/fixtures/sysml``) and models it makes up. These tests show
that the connector reads, pages, maps, matches and re-imports the JSON it is given and reports failures; they say
nothing about how a real Cameo (or any other server but that one SysON) behaves.
"""

from __future__ import annotations

import io
import json
import os
import time
import uuid
from pathlib import Path

import httpx
import pytest
from conftest import approve, new_item
from sqlalchemy import select

from almlight.core.errors import ValidationFailed
from almlight.core.secretbox import unseal
from almlight.modules.connectors import sysml
from almlight.modules.integrations.models import ExternalRef, IntegrationSetting
from almlight.modules.projects.models import Project

STUB = os.environ.get("SYSML_STUB_URL", "")
FIXTURES = Path(__file__).parent / "fixtures" / "sysml"
NS = uuid.UUID("5d1c7a52-0000-4000-8000-000000000000")  # the stub's namespace for ids


def _uid(name: str) -> str:
    return str(uuid.uuid5(NS, name))


PUMP, BULK, NOTHING = _uid("small"), _uid("large"), _uid("empty")
VEHICLE = json.loads((FIXTURES / "vehicle.project.json").read_text())[0]["@id"]
TOKEN = "s3cret-bearer-value"
OWNER = "an-ariadne-project"  # what a direct read of the server says it is for (the cache is kept per project)
FLOW_TEXT = "The pump station shall deliver at least 120 m3/h."
NOISE_TEXT = "The sound pressure level shall not exceed 70 dB(A) at 1 m."
ENERGY_TEXT = "The specific energy demand shall be below 0.5 kWh/m3."
# the kinds of the recorded model that are not requirements: skipped, so that an import of it stays small
REQUIREMENTS_ONLY = {"types": {k: "skip" for k in (
    "PartDefinition", "PartUsage", "ActionDefinition", "ActionUsage", "InterfaceDefinition", "InterfaceUsage",
    "PortDefinition", "UseCaseDefinition", "UseCaseUsage", "VerificationCaseDefinition", "VerificationCaseUsage",
    "ConcernDefinition", "ConcernUsage")}}


def owner_id(db, key: str):
    return db.execute(select(Project.id).where(Project.key == key)).scalar_one()


class Stub:
    """One namespace of the stub server: its own configuration, request log and cache keys."""

    def __init__(self) -> None:
        if not STUB:
            pytest.fail("SYSML_STUB_URL is not set: run these tests with compose.test.yaml (service sysml-stub)")
        self.ns = "t" + uuid.uuid4().hex[:10]
        self.base = f"{STUB}/{self.ns}"
        self.config()

    def config(self, **cfg) -> Stub:
        httpx.post(f"{STUB}/_stub/{self.ns}/config", json=cfg, timeout=10).raise_for_status()  # also clears the log
        return self

    def log(self) -> list[dict]:
        return httpx.get(f"{STUB}/_stub/{self.ns}/log", timeout=10).json()

    def asked(self, resource: str) -> list[dict]:
        return [e for e in self.log() if e["path"].endswith(f"/{resource}")]


@pytest.fixture
def stub() -> Stub:
    return Stub()


def settings_url(project: str) -> str:
    return f"/projects/{project}/connectors/sysml/settings"


def connect(api, project: str, srv: Stub, pid: str = PUMP, token: str | None = None, expect=200, **extra):
    return api.put(settings_url(project), {"base_url": srv.base, "project_id": pid, "token": token, **extra},
                   expect=expect)


def run(api, project: str, dry_run: bool = True, expect=200, **body):
    return api.post(f"/projects/{project}/connectors/sysml/import", {"dry_run": dry_run, **body}, expect=expect)


def message(res: dict) -> str:
    return res["error"]["message"]


def total(api, project: str, **params) -> int:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return api.get(f"/projects/{project}/items?limit=1&{qs}")["total"]


def by_title(api, project: str, **params) -> dict[str, dict]:
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return {i["title"]: i for i in api.get(f"/projects/{project}/items?limit=500&{qs}")["items"]}


def refs(api, project: str, key: str) -> list[dict]:
    return api.get(f"/projects/{project}/items/{key}/external-refs")


def link_set(api, project: str, key: str) -> set[tuple[str, str, str]]:
    return {(lk["type"], lk["direction"], lk["other"]["title"]) for lk in api.get(f"/projects/{project}/items/{key}/links")}


# --- ReqIF as the source of requirements that already exist -------------------------------------------------------

REQIF = """<?xml version="1.0" encoding="UTF-8"?>
<REQ-IF xmlns="http://www.omg.org/spec/ReqIF/20110401/reqif.xsd" xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <THE-HEADER><REQ-IF-HEADER IDENTIFIER="h1"><TITLE>Earlier requirements</TITLE></REQ-IF-HEADER></THE-HEADER>
  <CORE-CONTENT><REQ-IF-CONTENT>
    <DATATYPES>
      <DATATYPE-DEFINITION-STRING IDENTIFIER="dt-s" LONG-NAME="String" MAX-LENGTH="255"/>
      <DATATYPE-DEFINITION-XHTML IDENTIFIER="dt-x" LONG-NAME="XHTML"/>
    </DATATYPES>
    <SPEC-TYPES>
      <SPEC-OBJECT-TYPE IDENTIFIER="t-req" LONG-NAME="Requirement">
        <SPEC-ATTRIBUTES>
          <ATTRIBUTE-DEFINITION-STRING IDENTIFIER="a-id" LONG-NAME="ReqIF.ForeignID"><TYPE><DATATYPE-DEFINITION-STRING-REF>dt-s</DATATYPE-DEFINITION-STRING-REF></TYPE></ATTRIBUTE-DEFINITION-STRING>
          <ATTRIBUTE-DEFINITION-XHTML IDENTIFIER="a-text" LONG-NAME="ReqIF.Text"><TYPE><DATATYPE-DEFINITION-XHTML-REF>dt-x</DATATYPE-DEFINITION-XHTML-REF></TYPE></ATTRIBUTE-DEFINITION-XHTML>
        </SPEC-ATTRIBUTES>
      </SPEC-OBJECT-TYPE>
    </SPEC-TYPES>
    <SPEC-OBJECTS>%s</SPEC-OBJECTS>
  </REQ-IF-CONTENT></CORE-CONTENT>
</REQ-IF>"""

REQIF_OBJECT = """<SPEC-OBJECT IDENTIFIER="%s"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE><VALUES>
  <ATTRIBUTE-VALUE-STRING THE-VALUE="%s"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-id</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
  <ATTRIBUTE-VALUE-XHTML><DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>a-text</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
    <THE-VALUE><xhtml:div>%s</xhtml:div></THE-VALUE></ATTRIBUTE-VALUE-XHTML>
</VALUES></SPEC-OBJECT>"""


def import_reqif(api, project: str, *objects: tuple[str, str, str], type_key: str = "system_requirement") -> dict:
    """Requirements from an earlier ReqIF import: (ReqIF identifier, ID attribute, text)."""
    body = REQIF % "".join(REQIF_OBJECT % o for o in objects)
    data = {"dry_run": "false", "mapping": json.dumps({"types": {"Requirement": type_key}})}
    return api.post(f"/projects/{project}/import-reqif", data=data,
                    files={"file": ("earlier.reqif", io.BytesIO(body.encode()), "application/xml")})


def change_model(admin, project: str, *, id_field: bool = False, prefix: str | None = None) -> None:
    cfg = admin.get(f"/projects/{project}/config")["config"]
    t = next(t for t in cfg["item_types"] if t["key"] == "system_requirement")
    if id_field:
        t["fields"].append({"key": "req_id", "label": "ID", "type": "string"})
    if prefix:
        t["prefix"] = prefix
    admin.put(f"/projects/{project}/config", {"config": cfg})


# --- the happy path -------------------------------------------------------------------------------------------------


def test_connect_preview_and_import_over_http(team, project, stub, db):
    c, m = team["contributor"], team["manager"]
    stub.config(token=TOKEN)
    connect(c, project, stub, token=TOKEN, expect=403)
    s = connect(m, project, stub, token=TOKEN)
    assert s["project_name"] == "Pump station" and s["has_token"] and TOKEN not in json.dumps(s)
    assert {p["name"] for p in s["projects"]} == {"Vehicle", "Bulk", "Nothing yet", "Pump station"}

    preview = run(c, project)
    kinds = {t["kind"]: t["mapped"] for t in preview["analysis"]["types"]}
    assert kinds == {"RequirementUsage": "system_requirement", "RequirementDefinition": "system_requirement",
                     "PartDefinition": "system_element", "PartUsage": "system_element",
                     "ActionDefinition": "function", "PortDefinition": "interface", "InterfaceDefinition": "interface",
                     "UseCaseDefinition": "stakeholder_requirement", "VerificationCaseDefinition": "test_case"}
    assert {r["kind"]: r["mapped"] for r in preview["analysis"]["relations"]} == {
        "satisfy": "satisfies", "part of": "contains:reverse", "subrequirement of": "derives_from"}
    assert preview["dry_run"] and not preview["applied"] and preview["summary"]["created"] == 13, preview
    assert preview["summary"]["links"] == 4 and preview["summary"]["matched"] == 0 and preview["matches"] == []
    assert total(c, project) == 0  # a preview writes nothing

    res = run(c, project, dry_run=False)
    assert res["applied"] and res["summary"]["created"] == 13 and res["summary"]["links"] == 4, res
    items = by_title(c, project)
    flow = items["REQ-1 maxFlow"]
    assert flow["type_key"] == "system_requirement" and "120 m3/h" in c.get(f"/projects/{project}/items/{flow['key']}")["description"]
    assert "40,000 hours" in c.get(f"/projects/{project}/items/{items['ServiceLife']['key']}")["description"]  # from Documentation
    assert ("satisfies", "incoming", "motor") in link_set(c, project, flow["key"])
    assert ("derives_from", "outgoing", "REQ-3 energy") in link_set(c, project, items["REQ-3-1 peakEnergy"]["key"])
    assert ("contains", "incoming", "PumpUnit") in link_set(c, project, items["motor"]["key"])
    assert "anonymous" not in " ".join(items)  # the nameless part is not imported
    ref = refs(c, project, flow["key"])[0]
    assert ref["system"] == "sysml" and ref["external_id"] == _uid("RequirementUsage:PumpStation::maxFlow")
    assert ref["url"] == f"{stub.base}/api/rest/projects/{PUMP}/commits/{_uid('small-c1')}/elements/{ref['external_id']}"

    # the token travelled as a bearer header on every request, and is stored sealed
    log = stub.log()
    assert log and all(e["auth"] == f"Bearer {TOKEN}" for e in log)
    stored = db.execute(select(IntegrationSetting).where(IntegrationSetting.system == "sysml")).scalar_one()
    assert stored.secret != TOKEN and TOKEN not in json.dumps(stored.settings) and unseal(stored.secret) == TOKEN
    assert TOKEN not in json.dumps(c.get(settings_url(project)))
    assert TOKEN not in json.dumps(c.get(f"/projects/{project}/audit?limit=200"))


def test_viewer_cannot_import_and_import_needs_a_configured_project(team, project, stub):
    c, v, m = team["contributor"], team["viewer"], team["manager"]
    assert "Configure the SysML v2 server" in message(run(c, project, expect=422))
    connect(m, project, stub)
    run(v, project, expect=403)
    assert run(c, project)["summary"]["created"] == 13


# --- a recording of a real server ------------------------------------------------------------------------------------


def test_recording_of_a_real_server_is_read(team, project, stub):
    """The project *Vehicle* of a SysON server (the specification's example model), served as it was recorded."""
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub, pid=VEHICLE)
    preview = run(c, project)
    counts = {t["kind"]: t["count"] for t in preview["analysis"]["types"]}
    assert counts["RequirementUsage"] == 15 and counts["RequirementDefinition"] == 10
    assert counts["PartUsage"] > 100 and counts["PartDefinition"] > 50 and counts["ActionUsage"] > 20
    assert {"InterfaceUsage", "UseCaseUsage", "VerificationCaseDefinition", "ConcernDefinition"} <= set(counts)
    res = run(c, project, dry_run=False, mapping=REQUIREMENTS_ONLY)
    assert res["summary"]["created"] == 25 and res["summary"]["links"] > 0, res
    titles = by_title(c, project)
    # short names and texts as the server delivered them: in `text`, or in an owned Documentation record
    assert "1 vehicleMassRequirement" in titles and "2_1 cityFuelEconomyRequirement" in titles
    mass = c.get(f"/projects/{project}/items/{titles['MassRequirement']['key']}")["description"]
    assert "actual mass shall be less than the required mass" in mass
    own = c.get(f"/projects/{project}/items/{titles['1 vehicleMassRequirement']['key']}")["description"]
    assert "total mass of the vehicle" in own and "Assume total mass" in own
    # the server's text carries the comment decoration of the model file (" * " at line starts): not in the item
    texts = [c.get(f"/projects/{project}/items/{i['key']}")["description"]
             for i in c.get(f"/projects/{project}/items?limit=100")["items"]]
    torque = [t for t in texts if "as a function of RPM" in t]
    assert torque and all("*" not in t and "Table 1." in t for t in torque)
    again = run(c, project, dry_run=False, mapping=REQUIREMENTS_ONLY)
    assert again["summary"]["created"] == 0 and again["summary"]["unchanged"] == 25 and again["summary"]["links"] == 0


def test_a_short_name_is_not_unique_in_a_real_model(team, project, stub, admin):
    """In the recorded model two different requirements are both called `1`: that id may never pick an item."""
    c, m = team["contributor"], team["manager"]
    change_model(admin, project, id_field=True)
    mine = new_item(c, project, "system_requirement", "Written by hand", fields={"req_id": "1"})
    connect(m, project, stub, pid=VEHICLE)
    res = run(c, project, dry_run=False, mapping={**REQUIREMENTS_ONLY, "match": {"differing": True}})
    assert res["summary"]["matched"] == 0 and res["matches"] == []  # not even when told to link differing texts
    assert any(w.startswith("1 is the id of 2 elements of SysML v2") for w in res["warnings"]), res["warnings"]
    assert refs(c, project, mine["key"]) == []  # still the item nobody linked


def test_an_id_that_no_text_confirms_does_not_link_by_default(team, project, stub, admin):
    """In the recorded model `2_1` is the id of one requirement without text. A project whose ID field holds the same
    string for something else must not be taken over by it, but only on request."""
    c, m = team["contributor"], team["manager"]
    change_model(admin, project, id_field=True)
    other = new_item(c, project, "system_requirement", "Brake distance", fields={"req_id": "2_1"},
                     description="The vehicle shall stop within 40 m from 100 km/h.")
    connect(m, project, stub, pid=VEHICLE)
    res = run(c, project, mapping=REQUIREMENTS_ONLY)
    assert res["matches"] == [] and res["summary"]["created"] == 25
    assert any(w.startswith(f"2_1 fits {other['key']}, but its text is not the same as in SysML v2")
               for w in res["warnings"]), res["warnings"]
    # asked for explicitly, the preview shows the match with the difference marked
    chosen = run(c, project, mapping={**REQUIREMENTS_ONLY, "match": {"differing": True}})
    assert [(x["id"], x["item"], x["differs"]) for x in chosen["matches"]] == [("2_1", other["key"], True)]
    assert chosen["summary"]["created"] == 24
    # the default import leaves the item alone
    assert run(c, project, dry_run=False, mapping=REQUIREMENTS_ONLY)["summary"]["matched"] == 0
    assert refs(c, project, other["key"]) == []


# --- settings -----------------------------------------------------------------------------------------------------


def test_settings_are_validated(team, project, stub):
    m = team["manager"]
    for bad in ("ftp://host", "not a url", "http://user:pw@host:8080", "http://host:8080?x=1"):
        assert m.put(settings_url(project), {"base_url": bad}, expect=422)["error"]["message"], bad
    m.put(settings_url(project), {"base_url": stub.base, "project_id": "nope"}, expect=422)
    unreachable = m.put(settings_url(project), {"base_url": "http://127.0.0.1:9", "project_id": None}, expect=422)
    assert "not reachable" in message(unreachable)


def test_token_stays_with_its_server(team, project, db):
    """A stored token is sent to the server it was entered for; moving the address needs a token of its own."""
    m = team["manager"]
    first = Stub().config(token=TOKEN)
    second = Stub()  # asks for no token: what it receives is exactly what the connector sends
    connect(m, project, first, token=TOKEN)
    connect(m, project, first)  # same address, no token typed: the stored one is still used
    assert first.log()[-1]["auth"] == f"Bearer {TOKEN}"
    res = connect(m, project, second)  # a different address, no token typed
    assert second.log() and all(e["auth"] is None for e in second.log())
    assert not res["has_token"]
    assert db.execute(select(IntegrationSetting.secret)).scalar_one() == ""
    connect(m, project, second, token="another")
    assert second.log()[-1]["auth"] == "Bearer another"
    assert connect(m, project, second, clear_token=True)["has_token"] is False


def test_link_to_an_element_is_configurable(team, project, stub):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub)
    syson = "{base}/projects/{project}/edit"
    s = connect(m, project, stub, link_template=syson)
    assert s["link_template"] == syson and s["default_link"].startswith("{base}/api/rest/")
    run(c, project, dry_run=False)
    key = by_title(c, project)["REQ-2 noiseLevel"]["key"]
    assert refs(c, project, key)[0]["url"] == f"{stub.base}/projects/{PUMP}/edit"
    assert connect(m, project, stub)["link_template"] == syson  # not mentioned: unchanged
    assert connect(m, project, stub, link_template="")["link_template"] is None  # emptied: the API's own address
    for bad in ("javascript:alert(1)", "ftp://x/{element}", "{base}/{unknown}", "{base.__class__}", "x" * 600):
        connect(m, project, stub, link_template=bad, expect=422)


# --- paging ---------------------------------------------------------------------------------------------------------


def test_every_page_of_the_elements_is_read(stub):
    stub.config(size=1200)
    elements, name, commit = sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert name == "Bulk" and commit == _uid("large-c1")
    assert len(elements) == 1200 and len({e["@id"] for e in elements}) == 1200
    pages = stub.asked("elements")
    assert [p["query"].get("page[size]") for p in pages] == ["500", "500", "500"]
    assert "page[after]" not in pages[0]["query"]
    assert pages[1]["query"]["page[after]"] == elements[499]["@id"]  # the cursor is the last record of the page
    assert pages[2]["query"]["page[after]"] == elements[999]["@id"]


def test_a_server_may_send_smaller_pages_than_asked(stub):
    stub.config(size=1200, cap=200)
    elements, _, _ = sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert len(elements) == 1200
    assert len(stub.asked("elements")) == 6


def test_a_relative_next_link_is_followed(stub):
    stub.config(size=1200, link="relative")
    assert len(sysml.fetch(stub.base, BULK, None, owner=OWNER)[0]) == 1200


def test_a_server_that_does_not_page_answers_in_one_response(stub):
    """What the recorded SysON does: it ignores page[size] and sends everything."""
    stub.config(size=1200, paging=False)
    assert len(sysml.fetch(stub.base, BULK, None, owner=OWNER)[0]) == 1200
    assert len(stub.asked("elements")) == 1


def test_a_large_model_is_paged_and_parsed(stub, monkeypatch):
    monkeypatch.setattr(sysml, "PAGE_SIZE", 100)
    stub.config(size=5000)
    elements, name, commit = sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert len(elements) == 5000 and len(stub.asked("elements")) == 50
    model = sysml.to_model(elements, stub.base, BULK, name, commit=commit)
    assert len(model.objects) == 500 and model.objects[0].match_id == "LR-0001"


def test_a_big_model_over_the_api_shows_every_page_in_the_preview(team, project, stub):
    c, m = team["contributor"], team["manager"]
    stub.config(size=1200)
    connect(m, project, stub, pid=BULK)
    preview = run(c, project)
    assert preview["summary"]["created"] == 120 and preview["analysis"]["objects"] == 120
    assert len(stub.asked("elements")) == 3


def test_paging_that_would_never_end_is_refused(stub, tmp_path):
    token_stub = stub.config(size=1200, token=TOKEN, link="foreign")
    with pytest.raises(ValidationFailed) as foreign:
        sysml.fetch(stub.base, BULK, TOKEN, owner=OWNER)
    assert "another server" in foreign.value.message
    # nothing was sent to the other address (it would have carried the token)
    assert token_stub.log() and all(e["host"].startswith("sysml-stub") for e in token_stub.log())
    for link in ("loop", "stuck"):
        stub.config(size=1200, link=link)
        with pytest.raises(ValidationFailed) as e:
            sysml.fetch(stub.base, BULK, None, owner=OWNER)
        assert "does not advance" in e.value.message, link


def test_a_page_that_fails_leaves_no_cache(stub):
    stub.config(size=1200, fail_page={"page": 2, "status": 500})
    with pytest.raises(ValidationFailed) as e:
        sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert "answered 500" in e.value.message
    assert not sysml._cache_file(stub.base, BULK, _uid("large-c1"), OWNER, None).exists()  # half a model is never kept
    stub.config(size=1200)
    assert len(sysml.fetch(stub.base, BULK, None, owner=OWNER)[0]) == 1200


# --- failures ---------------------------------------------------------------------------------------------------------


def test_server_failures_are_explained(team, project, stub):
    c, m = team["contributor"], team["manager"]
    stub.config(token=TOKEN)
    wrong = connect(m, project, stub, token="wrong", expect=422)
    assert "refused access (401)" in message(wrong) and "wrong" not in json.dumps(wrong)
    assert "refused access" in message(connect(m, project, stub, expect=422))  # no token at all
    connect(m, project, stub, token=TOKEN)
    for what, status, expected in (("projects", 500, "answered 500 for /"), ("commits", 500, "answered 500"),
                                   ("elements", 500, "answered 500"), ("elements", 404, "answered 404"),
                                   ("elements", 403, "refused access (403)")):
        stub.config(token=TOKEN, fail={what: status})
        got = run(c, project, expect=422)
        assert expected in message(got), (what, status, got)
        assert total(c, project) == 0
    stub.config(token=TOKEN, bad={"elements": "json"})
    assert "did not answer with JSON" in message(run(c, project, expect=422))
    stub.config(token=TOKEN, bad={"elements": "shape"})
    assert "unexpected structure" in message(run(c, project, expect=422))
    stub.config(token=TOKEN, bad={"commits": "shape"})
    assert "unexpected structure" in message(run(c, project, expect=422))
    stub.config(token=TOKEN)
    assert run(c, project)["summary"]["created"] == 13  # and recovers once the server does


def test_a_redirect_is_not_followed_so_the_token_stays_put(team, project, stub):
    m = team["manager"]
    stub.config(token=TOKEN, redirect={"projects": True})
    res = connect(m, project, stub, token=TOKEN, expect=422)
    assert "answered 302" in message(res)
    assert len(stub.log()) == 1 and all(e["host"].startswith("sysml-stub") for e in stub.log())  # no second request


def test_failure_messages_follow_the_language(team, project, stub):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub)
    stub.config(fail={"elements": 500})
    de = c.post(f"/projects/{project}/connectors/sysml/import", {}, expect=422, headers={"Accept-Language": "de"})
    assert message(de).startswith("Der SysML-v2-Server antwortete 500")


def test_a_server_that_does_not_answer_in_time(team, project, stub, monkeypatch):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub)
    monkeypatch.setattr(sysml, "READ_TIMEOUT", 1.0)
    stub.config(slow={"elements": 4})
    started = time.monotonic()
    got = run(c, project, expect=422)
    assert "did not answer within 1 seconds" in message(got) and time.monotonic() - started < 3.5


def test_project_without_commits_and_unknown_project(team, project, stub):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub, pid=NOTHING)
    assert "has no commits" in message(run(c, project, expect=422))
    with pytest.raises(ValidationFailed) as e:
        sysml.fetch(stub.base, "no-such-project", None, owner=OWNER)
    assert "does not exist on the server" in e.value.message


def test_unusable_records_are_ignored_not_fatal(team, project, stub):
    c, m = team["contributor"], team["manager"]
    stub.config(bad={"elements": "junk"})
    connect(m, project, stub)
    res = run(c, project)
    assert res["summary"]["created"] == 13 and not res["errors"]
    assert any("without an element id were ignored" in w for w in res["warnings"])


def test_malformed_properties_do_not_break_the_parser():
    junk = [{"@id": "a", "@type": ["RequirementUsage"], "declaredName": "list as type"},
            {"@id": "b", "@type": "RequirementUsage", "declaredName": 5, "text": "plain string, not a list"},
            {"@id": "c", "@type": "RequirementUsage", "declaredName": "ok", "qualifiedName": 7, "owner": "no object",
             "declaredShortName": "  ", "text": [None, 3, "  ", "real text"], "documentation": [None, {"@id": "gone"}]},
            {"@id": "d", "@type": "PartUsage", "declaredName": "part", "owner": {"@id": "unknown"}},
            {"@id": "e", "@type": "SatisfyRequirementUsage", "satisfiedRequirement": "x", "satisfyingFeature": 4},
            {"@id": "c", "@type": "RequirementUsage", "declaredName": "repeated id"}, 12, None]
    model = sysml.to_model(junk, "http://s", "p", "P")
    assert [o.name for o in model.objects] == ["ok", "part"]
    ok = model.objects[0]
    assert ok.text == "real text" and ok.match_id is None and ok.path == [] and ok.fields == {}
    assert model.relations == [] and "2 SysML v2 records without an element id were ignored" in model.warnings[0]
    assert sysml.to_model([], "http://s", "p", "P").objects == []


# --- the cache -----------------------------------------------------------------------------------------------------


def test_the_model_is_cached_for_an_hour(team, project, stub, db):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub)
    stub.config()
    run(c, project)
    assert len(stub.asked("elements")) == 1
    run(c, project)
    run(c, project, dry_run=False)
    assert len(stub.asked("elements")) == 1 and len(stub.asked("commits")) == 3  # the model once, the commit list each time
    run(c, project, refresh=True)
    assert len(stub.asked("elements")) == 2  # "read again" bypasses the cache
    cache = sysml._cache_file(stub.base, PUMP, _uid("small-c1"), str(owner_id(db, project)), None)
    assert cache.exists()
    old = time.time() - sysml.CACHE_SECONDS - 60
    os.utime(cache, (old, old))
    run(c, project)
    assert len(stub.asked("elements")) == 3  # older than an hour: read again
    cache.write_text("{ this is not json")
    assert run(c, project)["summary"]["unchanged"] == 13
    assert len(stub.asked("elements")) == 4  # a damaged file is no cache
    cache.write_text('{"not": "a list"}')
    run(c, project)
    assert len(stub.asked("elements")) == 5


def test_a_newer_commit_is_not_hidden_by_the_cache(team, project, stub):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub)
    run(c, project, dry_run=False)
    stub.config(rev=2)  # the server has a second commit now: another cache key
    res = run(c, project)
    assert res["summary"]["updated"] == 1 and res["summary"]["created"] == 1 and len(stub.asked("elements")) == 1


# --- repeating an import -------------------------------------------------------------------------------------------


def versions(api, project: str) -> dict[str, int]:
    return {i["title"]: i["version_no"] for i in by_title(api, project).values()}


def test_repeating_an_import_changes_nothing_and_only_changed_elements_move(team, project, stub, db):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub)
    run(c, project, dry_run=False)
    before = versions(c, project)
    again = run(c, project, dry_run=False)
    assert again["summary"] == {"created": 0, "updated": 0, "unchanged": 13, "conflicts": 0, "frozen": 0, "skipped": 0,
                                "links": 0, "matched": 0}
    assert total(c, project) == 13 and versions(c, project) == before
    assert len(db.execute(select(ExternalRef).where(ExternalRef.system == "sysml")).all()) == 13
    # the second commit changes one requirement and adds one: exactly those two are touched
    stub.config(rev=2)
    changed = run(c, project, dry_run=False)
    assert changed["summary"]["updated"] == 1 and changed["summary"]["created"] == 1
    assert changed["summary"]["unchanged"] == 12
    flow = by_title(c, project)["REQ-1 maxFlow"]
    assert "150 m3/h" in c.get(f"/projects/{project}/items/{flow['key']}")["description"]
    assert flow["version_no"] == before["REQ-1 maxFlow"] + 1
    assert run(c, project, dry_run=False)["summary"]["unchanged"] == 14


def test_a_change_on_both_sides_is_reported_not_overwritten(team, project, stub):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub)
    run(c, project, dry_run=False)
    flow = by_title(c, project)["REQ-1 maxFlow"]["key"]
    c.patch(f"/projects/{project}/items/{flow}", {"title": "REQ-1 maxFlow (reworded in Ariadne)"})
    stub.config(rev=2)
    preview = run(c, project)  # the preview already says so
    assert preview["summary"]["conflicts"] == 1 and preview["summary"]["created"] == 1
    assert preview["summary"]["updated"] == 0
    assert "changed in Ariadne and in the source" in preview["warnings"][0] and flow in preview["warnings"][0]
    res = run(c, project, dry_run=False)
    assert res["summary"]["conflicts"] == 1
    item = c.get(f"/projects/{project}/items/{flow}")
    assert item["title"] == "REQ-1 maxFlow (reworded in Ariadne)" and "120 m3/h" in item["description"]
    again = run(c, project, dry_run=False)  # and it stays a conflict until a human settles it
    assert again["summary"]["conflicts"] == 1 and again["summary"]["updated"] == 0


# --- an item the project already has is linked, not duplicated ---------------------------------------------------------


def item_of_reqif(api, project: str, identifier: str) -> dict:
    for item in api.get(f"/projects/{project}/items?limit=200")["items"]:
        if any(r["system"] == "reqif" and r["external_id"] == identifier for r in refs(api, project, item["key"])):
            return item
    raise AssertionError(f"no item came from ReqIF object {identifier}")


def systems(api, project: str, key: str) -> set[str]:
    return {r["system"] for r in refs(api, project, key)}




def test_existing_requirements_are_linked_instead_of_duplicated(team, project, stub):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-1", "A-17", FLOW_TEXT), ("REQ-2", "A-18", NOISE_TEXT))
    flow, noise = item_of_reqif(c, project, "REQ-1"), item_of_reqif(c, project, "REQ-2")
    connect(m, project, stub)

    preview = run(c, project)
    assert preview["summary"]["matched"] == 2 and preview["summary"]["created"] == 11, preview["summary"]
    assert {(x["id"], x["item"], x["by"], x["differs"]) for x in preview["matches"]} == {
        ("REQ-1", flow["key"], "reqif", False), ("REQ-2", noise["key"], "reqif", False)}
    assert total(c, project) == 2 and systems(c, project, flow["key"]) == {"reqif"}  # the preview linked nothing

    res = run(c, project, dry_run=False)
    assert res["summary"]["matched"] == 2 and res["summary"]["created"] == 11 and total(c, project) == 13
    assert systems(c, project, flow["key"]) == {"reqif", "sysml"}  # one item, both origins
    after = c.get(f"/projects/{project}/items/{noise['key']}")  # linked, not rewritten
    assert after["version_no"] == 1 and after["title"] == noise["title"]
    assert ("satisfies", "incoming", "motor") in link_set(c, project, flow["key"])  # the trace lands on the old item
    sysml_ref = next(r for r in refs(c, project, flow["key"]) if r["system"] == "sysml")
    assert sysml_ref["external_id"] == _uid("RequirementUsage:PumpStation::maxFlow")
    assert sysml_ref["data"]["matched_by"] == "reqif" and sysml_ref["data"]["matched_id"] == "REQ-1"
    # repeating changes nothing, and the ReqIF side still recognises its own items
    again = run(c, project, dry_run=False)
    assert again["summary"]["matched"] == 0 and again["summary"]["created"] == 0 and again["summary"]["unchanged"] == 13
    assert total(c, project) == 13
    reimport = import_reqif(c, project, ("REQ-1", "A-17", FLOW_TEXT), ("REQ-2", "A-18", NOISE_TEXT))
    assert reimport["summary"]["created"] == 0 and total(c, project) == 13


QUIET = "Quiet operation, whatever that means."


def test_an_id_that_fits_but_a_text_that_does_not_is_not_linked_by_default(team, project, stub):
    """The id is the same, the requirement is another one: the safe outcome is a second item, not a silent merge."""
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-1", "A-17", FLOW_TEXT), ("REQ-2", "A-18", QUIET))
    flow, quiet = item_of_reqif(c, project, "REQ-1"), item_of_reqif(c, project, "REQ-2")
    connect(m, project, stub)

    preview = run(c, project)
    assert [(x["id"], x["item"]) for x in preview["matches"]] == [("REQ-1", flow["key"])]  # only the confirmed one
    assert preview["summary"]["matched"] == 1 and preview["summary"]["created"] == 12
    assert any(w.startswith(f"REQ-2 fits {quiet['key']}, but its text is not the same as in SysML v2")
               for w in preview["warnings"]), preview["warnings"]
    # on request the preview shows the other one too, with the difference marked
    chosen = run(c, project, mapping={"match": {"differing": True}})
    assert {(x["id"], x["differs"]) for x in chosen["matches"]} == {("REQ-1", False), ("REQ-2", True)}
    assert total(c, project) == 2  # a preview, either way

    res = run(c, project, dry_run=False)  # the default import
    assert res["summary"]["matched"] == 1 and res["summary"]["created"] == 12 and total(c, project) == 14
    assert systems(c, project, quiet["key"]) == {"reqif"}  # never linked
    after = c.get(f"/projects/{project}/items/{quiet['key']}")
    assert after["version_no"] == 1 and "whatever" in after["description"]


def test_linking_although_the_text_differs_keeps_the_item_as_it_is(team, project, stub):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-2", "A-18", QUIET))
    quiet = item_of_reqif(c, project, "REQ-2")
    connect(m, project, stub)
    res = run(c, project, dry_run=False, mapping={"match": {"differing": True}})
    assert res["summary"]["matched"] == 1 and res["summary"]["created"] == 12 and total(c, project) == 13
    assert any(quiet["key"] in w and "text differs" in w for w in res["warnings"]), res["warnings"]
    assert systems(c, project, quiet["key"]) == {"reqif", "sysml"}
    after = c.get(f"/projects/{project}/items/{quiet['key']}")
    assert after["version_no"] == 1 and after["title"] == quiet["title"] and "whatever" in after["description"]


def test_the_requirement_id_field_of_the_model_finds_items(team, project, stub, admin):
    c, m = team["contributor"], team["manager"]
    change_model(admin, project, id_field=True)
    mine = new_item(c, project, "system_requirement", "Noise limit", fields={"req_id": "REQ-2"}, description=NOISE_TEXT)
    connect(m, project, stub)
    preview = run(c, project)
    assert [(x["id"], x["item"], x["by"]) for x in preview["matches"]] == [("REQ-2", mine["key"], "id_field")]
    run(c, project, dry_run=False)
    assert total(c, project) == 13  # 12 new, and the one that was there
    created = by_title(c, project)["REQ-1 maxFlow"]
    assert c.get(f"/projects/{project}/items/{created['key']}")["fields"]["req_id"] == "REQ-1"  # the id is kept
    assert run(c, project, dry_run=False)["summary"]["unchanged"] == 13


def test_the_item_key_matches_only_when_switched_on(team, project, stub, admin):
    c, m = team["contributor"], team["manager"]
    change_model(admin, project, prefix="REQ")
    a = new_item(c, project, "system_requirement", "Hand-written one", description=FLOW_TEXT)
    b = new_item(c, project, "system_requirement", "Hand-written two", description=NOISE_TEXT)
    assert (a["key"], b["key"]) == ("REQ-1", "REQ-2")  # the same strings as the ids in the model, by coincidence
    connect(m, project, stub)
    default = run(c, project)
    assert default["matches"] == [] and default["summary"]["created"] == 13
    by_key = run(c, project, mapping={"match": {"by": ["key"]}})
    assert {(x["id"], x["item"], x["by"]) for x in by_key["matches"]} == {("REQ-1", "REQ-1", "key"),
                                                                          ("REQ-2", "REQ-2", "key")}
    done = run(c, project, dry_run=False, mapping={"match": {"by": ["key"]}})
    assert done["summary"]["matched"] == 2 and total(c, project) == 13


def test_the_reqif_id_attribute_matches_only_when_switched_on(team, project, stub):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("guid-77", "REQ-3", ENERGY_TEXT))
    old = item_of_reqif(c, project, "guid-77")
    connect(m, project, stub)
    assert run(c, project)["matches"] == []  # the identifier is another one, the ID attribute is not asked
    ident = run(c, project, mapping={"match": {"by": ["reqif_ident"]}})
    assert [(x["id"], x["item"], x["by"]) for x in ident["matches"]] == [("REQ-3", old["key"], "reqif_ident")]


# --- ... and nothing unrelated is ever merged ------------------------------------------------------------------------


def test_an_id_that_fits_an_item_of_another_type_does_not_match(team, project, stub):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-1", "x", FLOW_TEXT), type_key="stakeholder_requirement")
    connect(m, project, stub)
    res = run(c, project)
    assert res["matches"] == [] and res["summary"]["created"] == 13
    assert any("REQ-1 fits" in w and "stakeholder_requirement" in w and "mapped to system_requirement" in w
               for w in res["warnings"]), res["warnings"]
    mapped = run(c, project, mapping={"types": {"RequirementUsage": "stakeholder_requirement"}})
    assert [x["id"] for x in mapped["matches"]] == ["REQ-1"]  # the mapping is the customer's: with it, it fits


def test_an_id_that_fits_two_items_does_not_match(team, project, stub, db):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-2", "y", "First"))
    twin = new_item(c, project, "system_requirement", "Twin")
    from almlight.modules.items.models import Item

    item = db.execute(select(Item).where(Item.key == twin["key"])).scalar_one()
    db.add(ExternalRef(project_id=item.project_id, item_id=item.id, system="reqif", kind="spec_object",
                       external_id="REQ-2", title="Twin", data={}))  # a second file can carry the same identifier
    db.commit()
    connect(m, project, stub)
    res = run(c, project)
    assert res["matches"] == [] and any("REQ-2 fits several items" in w for w in res["warnings"]), res["warnings"]
    assert run(c, project, dry_run=False)["summary"]["created"] == 13  # both stay as they were, a new item is added


def test_a_deleted_item_is_not_matched(team, project, stub):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-1", "z", "Gone soon"))
    gone = item_of_reqif(c, project, "REQ-1")
    m.delete(f"/projects/{project}/items/{gone['key']}")
    connect(m, project, stub)
    res = run(c, project)
    assert res["matches"] == [] and res["summary"]["created"] == 13


def test_an_item_that_is_already_an_element_is_not_taken_twice(team, project, stub):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-1", "z", FLOW_TEXT))
    connect(m, project, stub)
    assert run(c, project, dry_run=False)["summary"]["matched"] == 1
    stub.config(rev=3)  # a second element now carries the id REQ-1 as well
    res = run(c, project)
    assert res["matches"] == [] and res["summary"]["created"] == 2  # REQ-4 and the second REQ-1
    assert any("already linked to another element of SysML v2" in w for w in res["warnings"]), res["warnings"]


def test_two_ids_that_lead_to_one_item_match_neither(team, project, stub):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-1", "REQ-2", FLOW_TEXT))
    connect(m, project, stub)
    res = run(c, project, mapping={"match": {"by": ["reqif", "reqif_ident"], "differing": True}})
    assert res["matches"] == [] and any("fits several ids" in w for w in res["warnings"]), res["warnings"]


def test_matching_can_be_switched_off_and_is_validated(team, project, stub):
    c, m = team["contributor"], team["manager"]
    import_reqif(c, project, ("REQ-1", "q", FLOW_TEXT))
    connect(m, project, stub)
    assert run(c, project, mapping={"match": "off"})["matches"] == []
    assert run(c, project, mapping={"match": {"by": []}})["matches"] == []
    assert len(run(c, project, mapping={"match": True})["matches"]) == 1
    assert "Unknown match source 'label'" in message(run(c, project, mapping={"match": {"by": ["label"]}}, expect=422))
    assert "match must be" in message(run(c, project, mapping={"match": 7}, expect=422))
    assert "match must be" in message(run(c, project, mapping={"match": {"by": "key"}}, expect=422))
    assert "match must be" in message(run(c, project, mapping={"match": {"differing": "yes"}}, expect=422))
    assert "match must be" in message(run(c, project, mapping={"match": {"by": ["key"], "typo": True}}, expect=422))
    off = run(c, project, dry_run=False, mapping={"match": "off"})
    assert off["summary"]["created"] == 13 and total(c, project) == 14  # as before: a second item


def linked_pair(c, m, project, stub):
    import_reqif(c, project, ("REQ-1", "a", FLOW_TEXT), ("REQ-2", "b", NOISE_TEXT))
    connect(m, project, stub)
    run(c, project, dry_run=False)
    return item_of_reqif(c, project, "REQ-1")["key"]


def test_a_linked_item_takes_over_a_later_change_of_the_source(team, project, stub):
    c, m = team["contributor"], team["manager"]
    flow = linked_pair(c, m, project, stub)
    stub.config(rev=2)  # REQ-1 changes in the source; nobody touched the item in Ariadne
    res = run(c, project, dry_run=False)
    assert res["summary"]["updated"] == 1 and res["summary"]["conflicts"] == 0
    assert "150 m3/h" in c.get(f"/projects/{project}/items/{flow}")["description"]


def test_a_linked_item_edited_in_ariadne_reports_a_conflict(team, project, stub):
    c, m = team["contributor"], team["manager"]
    flow = linked_pair(c, m, project, stub)
    c.patch(f"/projects/{project}/items/{flow}", {"title": "Flow (edited here)"})
    stub.config(rev=2)
    res = run(c, project, dry_run=False)
    assert res["summary"]["conflicts"] == 1 and res["summary"]["updated"] == 0
    item = c.get(f"/projects/{project}/items/{flow}")
    assert item["title"] == "Flow (edited here)" and "120 m3/h" in item["description"]


def test_an_approved_item_is_reported_as_frozen_not_changed(team, project, stub):
    c, m, r = team["contributor"], team["manager"], team["reviewer"]
    connect(m, project, stub)
    run(c, project, dry_run=False)
    flow = by_title(c, project)["REQ-1 maxFlow"]["key"]
    c.post(f"/projects/{project}/items/{flow}/transitions/submit", {})
    approve(flow, project, c, r)
    stub.config(rev=2)
    res = run(c, project, dry_run=False)
    assert res["summary"]["frozen"] == 1 and res["summary"]["updated"] == 0 and res["summary"]["created"] == 1
    assert any(flow in w and "frozen" in w for w in res["warnings"]), res["warnings"]
    assert "120 m3/h" in c.get(f"/projects/{project}/items/{flow}")["description"]


# --- the read of a server is bounded -----------------------------------------------------------------------------------


def test_an_address_that_cannot_be_read_is_another_server_not_an_error(team, project, stub):
    for url in ("http://host:8080.evil.com/", "http://host:99999/", "http://host:abc/x", "http://[::1/", "http://[::1]:99999/"):
        assert sysml._origin(url) is None, url
    base = sysml._origin("http://sysml-stub:8000")
    for url in ("", "//other:70000/p", "http://sysml-stub:8000@evil/", "http://sysml-stub:8000.evil.invalid/", "ht!tp://x"):
        assert sysml._origin(url) != base, url
    for link in ("badport", "bigport"):  # the same, as a server's Link header
        stub.config(size=1200, link=link, token=TOKEN)
        with pytest.raises(ValidationFailed) as e:
            sysml.fetch(stub.base, BULK, TOKEN, owner=OWNER)
        assert "another server" in e.value.message, link
        assert all(x["host"].startswith("sysml-stub") for x in stub.log())  # nothing went anywhere else
    connect(team["manager"], project, stub, pid=BULK, token=TOKEN)
    assert "another server" in message(run(team["contributor"], project, expect=422))  # a refusal, not a 500


def test_a_base_url_with_an_unreadable_port_is_refused(team, project):
    for bad in ("http://sysml-stub:99999", "http://sysml-stub:80x", "http://sysml-stub:8000.evil.invalid:1"):
        team["manager"].put(settings_url(project), {"base_url": bad}, expect=422)


def test_a_server_may_not_send_more_bytes_than_the_budget(stub, monkeypatch):
    monkeypatch.setattr(sysml, "MAX_BYTES", 2**20)
    stub.config(size=5000)  # about 1.5 MB in all
    with pytest.raises(ValidationFailed) as e:
        sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert "sent more than 1 MB" in e.value.message
    assert not sysml._cache_file(stub.base, BULK, _uid("large-c1"), OWNER, None).exists()
    stub.config(size=1200)  # a model that fits the budget is read as before
    assert len(sysml.fetch(stub.base, BULK, None, owner=OWNER)[0]) == 1200


def test_a_compressed_answer_counts_by_what_it_expands_to(stub, monkeypatch):
    monkeypatch.setattr(sysml, "MAX_BYTES", 2**20)
    stub.config(bomb={"elements": True})  # 5 MB of elements, a few dozen KB on the wire
    with pytest.raises(ValidationFailed) as e:
        sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert "sent more than 1 MB" in e.value.message


def test_a_server_may_not_send_more_records_than_the_budget(stub, monkeypatch):
    monkeypatch.setattr(sysml, "MAX_RECORDS", 500)
    stub.config(size=1200)
    with pytest.raises(ValidationFailed) as e:
        sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert "more than 500 elements" in e.value.message


def test_the_whole_read_has_a_deadline_across_pages(team, project, stub, monkeypatch):
    monkeypatch.setattr(sysml, "PAGE_SIZE", 100)
    monkeypatch.setattr(sysml, "MAX_SECONDS", 1.0)
    stub.config(size=1200, slow={"elements": 0.6})  # every page is quick enough for the per-read timeout
    started = time.monotonic()
    with pytest.raises(ValidationFailed) as e:
        sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert "did not finish within 1 seconds" in e.value.message and time.monotonic() - started < 5
    assert len(stub.asked("elements")) < 12  # it stopped, it did not read on


def test_a_trickle_is_stopped_by_the_deadline_too(stub, monkeypatch):
    monkeypatch.setattr(sysml, "MAX_SECONDS", 1.0)
    stub.config(size=1200, drip={"elements": 0.2})  # 1000 bytes, a pause, 1000 bytes ... for over a minute
    started = time.monotonic()
    with pytest.raises(ValidationFailed) as e:
        sysml.fetch(stub.base, BULK, None, owner=OWNER)
    assert "did not finish within 1 seconds" in e.value.message and time.monotonic() - started < 5


# --- the cache and the audit trail -----------------------------------------------------------------------------------------


def test_the_cache_is_not_shared_between_ariadne_projects_or_tokens(team, project, stub, admin):
    admin.post("/projects", {"key": "PY", "name": "Second", "template": "systems_engineering"})
    connect(admin, project, stub)
    connect(admin, "PY", stub)
    run(admin, project)
    assert len(stub.asked("elements")) == 1
    run(admin, project)
    assert len(stub.asked("elements")) == 1  # the same project reads its own copy
    run(admin, "PY")  # another project, the same server, project and commit: the server is asked again
    assert len(stub.asked("elements")) == 2
    # and the same Ariadne project with another token (the server decides afresh what a token may see)
    sysml.fetch(stub.base, PUMP, "token-one", owner=OWNER)
    sysml.fetch(stub.base, PUMP, "token-one", owner=OWNER)
    assert len(stub.asked("elements")) == 3
    sysml.fetch(stub.base, PUMP, "token-two", owner=OWNER)
    assert len(stub.asked("elements")) == 4


def configured_details(db, project: str) -> list[dict]:
    from almlight.modules.audit.models import AuditEntry

    rows = db.execute(select(AuditEntry).where(AuditEntry.action == "connector.configured",
                                               AuditEntry.project_id == owner_id(db, project))
                      .order_by(AuditEntry.id)).scalars()
    return [r.details for r in rows]


def test_a_changed_or_cleared_token_leaves_a_mark_in_the_audit_trail(team, project, stub, db):
    m = team["manager"]
    other = Stub()
    connect(m, project, stub)  # no token at all
    connect(m, project, stub, token=TOKEN)  # set
    connect(m, project, stub)  # kept: nothing typed
    connect(m, project, stub, clear_token=True)  # cleared
    connect(m, project, stub, token=TOKEN)  # set again
    connect(m, project, other)  # the address moved: the stored token is dropped
    flags = [(d["token_changed"], d["token_cleared"], d["token_dropped_on_move"]) for d in configured_details(db, project)]
    assert flags == [(False, False, False), (True, False, False), (False, False, False), (False, True, False),
                     (True, False, False), (False, False, True)]
    assert TOKEN not in json.dumps(configured_details(db, project))


# --- logic found in review ---------------------------------------------------------------------------------------------


def test_a_stale_reference_on_an_item_of_another_type_is_no_competitor(team, project, stub, admin):
    """One item of the mapped type fits through the ID field; an item of another type carries the same ReqIF
    identifier. Only items of the mapped type count, so there is nothing ambiguous."""
    c, m = team["contributor"], team["manager"]
    change_model(admin, project, id_field=True)
    mine = new_item(c, project, "system_requirement", "Noise limit", fields={"req_id": "REQ-2"}, description=NOISE_TEXT)
    import_reqif(c, project, ("REQ-2", "x", "A stakeholder wish"), type_key="stakeholder_requirement")
    connect(m, project, stub)
    res = run(c, project)
    assert [(x["id"], x["item"], x["by"]) for x in res["matches"]] == [("REQ-2", mine["key"], "id_field")], res["warnings"]
    assert res["summary"]["created"] == 12
    assert not any("fits several items" in w for w in res["warnings"])
    assert any("REQ-2 fits" in w and "stakeholder_requirement" in w for w in res["warnings"])  # still said


def test_a_new_link_template_reaches_items_that_are_already_imported(team, project, stub):
    c, m = team["contributor"], team["manager"]
    connect(m, project, stub)
    run(c, project, dry_run=False)
    key = by_title(c, project)["REQ-2 noiseLevel"]["key"]
    assert refs(c, project, key)[0]["url"].startswith(f"{stub.base}/api/rest/projects/{PUMP}/")
    syson = f"{stub.base}/projects/{PUMP}/edit"
    connect(m, project, stub, link_template="{base}/projects/{project}/edit")
    preview = run(c, project)  # a preview shows nothing new and writes nothing
    assert preview["summary"]["unchanged"] == 13
    assert refs(c, project, key)[0]["url"].startswith(f"{stub.base}/api/rest/")
    res = run(c, project, dry_run=False)
    assert res["summary"]["unchanged"] == 13 and res["summary"]["created"] == 0 and res["summary"]["updated"] == 0
    assert refs(c, project, key)[0]["url"] == syson
    assert c.get(f"/projects/{project}/items/{key}")["version_no"] == 1  # the item itself did not change
    connect(m, project, stub, link_template="")  # and back to the API's own address
    run(c, project, dry_run=False)
    assert refs(c, project, key)[0]["url"].startswith(f"{stub.base}/api/rest/projects/{PUMP}/")


def test_a_hostile_address_is_a_refusal_not_a_server_error(team, project):
    m = team["manager"]
    for bad in ("http://[::1", "http://[::1]:99999", "http://[fe80::1%25"):
        with pytest.raises(ValidationFailed):
            sysml.check_base(bad)
        m.put(settings_url(project), {"base_url": bad}, expect=422)
    for bad in ("http://[::1/{element}", "{base}:99999/x", "http://[::1]:x/{element}"):
        with pytest.raises(ValidationFailed):
            sysml.check_link_template(bad)
        m.put(settings_url(project), {"base_url": "http://sysml-stub:8000", "link_template": bad}, expect=422)


def test_two_reads_of_one_model_at_the_same_time_do_not_collide_in_the_cache(stub, monkeypatch):
    import pathlib
    from concurrent.futures import ThreadPoolExecutor

    stub.config(size=1200)
    original = pathlib.Path.replace

    def slow_replace(self, target):  # both readers are between writing and moving their file at the same time
        time.sleep(0.4)
        return original(self, target)

    monkeypatch.setattr(pathlib.Path, "replace", slow_replace)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(sysml.fetch, stub.base, BULK, None, True, owner=OWNER) for _ in range(2)]
        results = [f.result() for f in futures]  # raises when one of them failed after reading everything
    assert all(len(r[0]) == 1200 for r in results)
    cache = sysml._cache_file(stub.base, BULK, _uid("large-c1"), OWNER, None)
    assert cache.exists() and not list(cache.parent.glob(f"{cache.name}.*.part"))  # no temporary file is left


def test_the_id_field_of_a_type_is_looked_up_once_per_type_not_once_per_element(team, project, stub, admin, db):
    from almlight.modules.connectors import pipeline
    from almlight.modules.projects.models import Project

    change_model(admin, project, id_field=True)
    elements, name, commit = sysml.fetch(stub.base, PUMP, None, owner=OWNER)
    model = sysml.to_model(elements, stub.base, PUMP, name, commit=commit)
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    type_of = sysml.suggestion(proj, model).types
    mapped = {t for t in type_of.values() if t}
    calls = []
    original = pipeline._target_fields
    pipeline._target_fields = lambda p, t: calls.append(t) or original(p, t)
    try:
        pipeline.find_matches(db, proj, model, type_of, {}, pipeline.MATCH_DEFAULT)
    finally:
        pipeline._target_fields = original
    assert len(model.objects) > len(mapped) and sorted(calls) == sorted(mapped)  # once per type
