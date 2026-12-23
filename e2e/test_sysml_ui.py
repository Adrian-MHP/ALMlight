"""The SysML v2 connector in the browser, against the stub server (e2e/sysml_stub.py, service ``sysml-stub``).

Connect with a bearer token, choose the project, preview, see which existing requirement would be linked instead
of duplicated, import, repeat. This shows the connector card, the wizard and the preview against the JSON the stub
serves; it says nothing about how a real SysML v2 server behaves.

Needs a freshly started app (``down -v``, then ``up -d --build app``): it counts what the first import creates.
"""

import json
import os
import re
import uuid

from playwright.sync_api import Page, expect

from conftest import choose, login, shot

STUB = os.environ.get("SYSML_STUB_URL", "http://sysml-stub:8000")
DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"
TOKEN = "e2e-bearer-token"

OLD_REQIF = """<?xml version="1.0" encoding="UTF-8"?>
<REQ-IF xmlns="http://www.omg.org/spec/ReqIF/20110401/reqif.xsd" xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <THE-HEADER><REQ-IF-HEADER IDENTIFIER="h"><TITLE>Earlier export</TITLE></REQ-IF-HEADER></THE-HEADER>
  <CORE-CONTENT><REQ-IF-CONTENT>
    <DATATYPES><DATATYPE-DEFINITION-XHTML IDENTIFIER="dt-x" LONG-NAME="XHTML"/></DATATYPES>
    <SPEC-TYPES><SPEC-OBJECT-TYPE IDENTIFIER="t-req" LONG-NAME="Requirement"><SPEC-ATTRIBUTES>
      <ATTRIBUTE-DEFINITION-XHTML IDENTIFIER="a-text" LONG-NAME="ReqIF.Text"><TYPE><DATATYPE-DEFINITION-XHTML-REF>dt-x</DATATYPE-DEFINITION-XHTML-REF></TYPE></ATTRIBUTE-DEFINITION-XHTML>
    </SPEC-ATTRIBUTES></SPEC-OBJECT-TYPE></SPEC-TYPES>
    <SPEC-OBJECTS><SPEC-OBJECT IDENTIFIER="REQ-2"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE><VALUES>
      <ATTRIBUTE-VALUE-XHTML><DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>a-text</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
        <THE-VALUE><xhtml:div>The sound pressure level shall not exceed 70 dB(A) at 1 m.</xhtml:div></THE-VALUE></ATTRIBUTE-VALUE-XHTML>
    </VALUES></SPEC-OBJECT></SPEC-OBJECTS>
  </REQ-IF-CONTENT></CORE-CONTENT>
</REQ-IF>"""


def stub(page: Page, **config) -> str:
    """A fresh namespace on the stub with this configuration; returns the address to enter in the UI."""
    ns = "ui" + uuid.uuid4().hex[:8]
    assert page.request.post(f"{STUB}/_stub/{ns}/config", data=config).ok
    return f"{STUB}/{ns}"


def stub_log(page: Page, base: str) -> list[dict]:
    return page.request.get(f"{STUB}/_stub/{base.rsplit('/', 1)[1]}/log").json()


def connect(page: Page, base: str, token: str | None = None, link: str | None = None) -> None:
    page.goto("/p/DEMO/connectors")
    card = page.get_by_test_id("tool-sysml")
    card.get_by_test_id("sysml-url").fill(base)
    if token:
        card.locator("input[type=password]").fill(token)
    if link:
        card.get_by_test_id("sysml-link").fill(link)
    card.get_by_test_id("sysml-connect").click()
    choose(page, "sysml-project", "Pump station")
    expect(card.get_by_test_id("conn-sysml-import")).to_be_visible()


def test_sysml_connect_preview_match_import_and_repeat(page: Page):
    login(page, "max", DEMO_PW)
    # a requirement that is in the project already, from an earlier ReqIF import, with the id the model uses
    res = page.request.post(f"{API}/import-reqif", multipart={
        "file": {"name": "earlier.reqif", "mimeType": "application/xml", "buffer": OLD_REQIF.encode()},
        "dry_run": "false", "mapping": json.dumps({"types": {"Requirement": "system_requirement"}})})
    assert res.ok and res.json()["summary"]["created"] == 1, res.text()
    before = page.request.get(f"{API}/items?limit=1").json()["total"]

    base = stub(page, token=TOKEN)
    connect(page, base, TOKEN)
    page.get_by_test_id("conn-sysml-import").click()
    wizard = page.get_by_test_id("conn-wizard")
    wizard.get_by_test_id("conn-preview-run").click()
    expect(wizard.get_by_test_id("conn-types")).to_contain_text("RequirementUsage")
    matches = wizard.get_by_test_id("conn-matches")
    expect(matches).to_have_count(1)
    expect(matches.get_by_test_id("match-REQ-2")).to_contain_text("noiseLevel")
    expect(matches.get_by_test_id("match-REQ-2")).to_contain_text("ReqIF identifier")
    expect(wizard.get_by_test_id("conn-preview")).to_contain_text("12 new")
    expect(wizard.get_by_test_id("conn-preview")).to_contain_text("1 linked to existing items")
    shot(page, "76-sysml-preview")
    assert page.request.get(f"{API}/items?limit=1").json()["total"] == before  # the preview wrote nothing

    wizard.get_by_test_id("conn-apply").click()
    expect(page.get_by_text(re.compile(r"Imported: 12 created.*1 linked to existing items"))).to_be_visible()
    assert page.request.get(f"{API}/items?limit=1").json()["total"] == before + 12  # not 13: REQ-2 was linked
    old = page.request.get(f"{API}/items?q=sound pressure&limit=20").json()["items"][0]
    systems = {r["system"] for r in page.request.get(f"{API}/items/{old['key']}/external-refs").json()}
    assert systems == {"reqif", "sysml"}
    log = stub_log(page, base)  # every request of the connector carried the token
    assert log and all(e["auth"] == f"Bearer {TOKEN}" for e in log)

    # repeating: nothing is new, nothing is linked, no match table
    page.get_by_test_id("conn-sysml-import").click()
    wizard = page.get_by_test_id("conn-wizard")
    wizard.get_by_test_id("conn-preview-run").click()
    expect(wizard.get_by_test_id("conn-preview")).to_contain_text("0 new")
    expect(wizard.get_by_test_id("conn-preview")).to_contain_text("13 unchanged")
    expect(wizard.get_by_test_id("conn-matches")).to_have_count(0)
    shot(page, "77-sysml-repeat")


def test_sysml_address_of_the_element_is_configurable(page: Page):
    login(page, "max", DEMO_PW)
    connect(page, stub(page), link="{base}/projects/{project}/edit")
    saved = page.request.get(f"{API}/connectors/sysml/settings").json()
    assert saved["link_template"] == "{base}/projects/{project}/edit"
    page.reload()
    expect(page.get_by_test_id("tool-sysml").get_by_test_id("sysml-link")).to_have_value("{base}/projects/{project}/edit")
    # an address that is not one is refused, with the reason
    page.get_by_test_id("tool-sysml").get_by_test_id("sysml-link").fill("javascript:alert(1)")
    page.get_by_test_id("tool-sysml").get_by_test_id("sysml-connect").click()
    expect(page.get_by_text("must be an http(s) address")).to_be_visible()
    assert page.request.get(f"{API}/connectors/sysml/settings").json()["link_template"] == "{base}/projects/{project}/edit"


def test_sysml_server_error_is_shown_and_nothing_is_written(page: Page):
    login(page, "max", DEMO_PW)
    connect(page, stub(page, fail={"elements": 500}))
    before = page.request.get(f"{API}/items?limit=1").json()["total"]
    page.get_by_test_id("conn-sysml-import").click()
    wizard = page.get_by_test_id("conn-wizard")
    wizard.get_by_test_id("conn-preview-run").click()
    expect(page.get_by_text("Import failed")).to_be_visible()
    expect(page.get_by_text(re.compile("answered 500"))).to_be_visible()
    expect(wizard.get_by_test_id("conn-apply")).to_be_disabled()
    assert page.request.get(f"{API}/items?limit=1").json()["total"] == before
    shot(page, "78-sysml-error")


def test_sysml_import_applies_only_what_the_preview_showed(page: Page):
    """Changing the matching setting after the preview must not leave Import enabled: it would apply a setting
    (for example linking items although their texts differ) that nobody has seen."""
    login(page, "max", DEMO_PW)
    connect(page, stub(page))
    page.get_by_test_id("conn-sysml-import").click()
    wizard = page.get_by_test_id("conn-wizard")
    apply = wizard.get_by_test_id("conn-apply")
    expect(apply).to_be_disabled()  # nothing previewed yet
    wizard.get_by_test_id("conn-preview-run").click()
    expect(wizard.get_by_test_id("conn-preview")).to_be_visible()
    expect(apply).to_be_enabled()
    choose(page, "conn-match", "Always create new items")
    expect(apply).to_be_disabled()
    expect(wizard.get_by_test_id("conn-stale")).to_be_visible()
    choose(page, "conn-match", "Link them by requirement id")
    expect(apply).to_be_enabled()  # exactly what was previewed again
    wizard.get_by_text("Also link when the text is not the same as in the model").click()
    expect(apply).to_be_disabled()
    wizard.get_by_test_id("conn-preview-run").click()
    expect(apply).to_be_enabled()
    expect(wizard.get_by_test_id("conn-stale")).to_have_count(0)
