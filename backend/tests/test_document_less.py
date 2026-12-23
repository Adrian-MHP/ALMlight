"""An information model with NO document type: requirements are individual items, there are no specifications.

Three places used to assume a document exists: the assistant listed every item as a "document", the ReqIF import's
item-level branch had no test at all, and (in the browser) the Baselines collections picker. The browser part is
``CollectionsPanel.tsx``; the other two are here.
"""

from __future__ import annotations

import io
import json

import pytest
from conftest import new_item

# fixtures and helpers of the assistant tests, so this file speaks to the assistant exactly as they do
from test_assistant import call, model, thread_of
from test_assistant import configured as configured  # noqa: F401 — the fixture, under its own name

from almlight.modules.assistant import llm

REQIF = """<?xml version="1.0" encoding="UTF-8"?>
<REQ-IF xmlns="http://www.omg.org/spec/ReqIF/20110401/reqif.xsd" xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <THE-HEADER><REQ-IF-HEADER IDENTIFIER="h1"><TITLE>Requirements</TITLE></REQ-IF-HEADER></THE-HEADER>
  <CORE-CONTENT><REQ-IF-CONTENT>
    <DATATYPES>
      <DATATYPE-DEFINITION-STRING IDENTIFIER="dt-s" LONG-NAME="String" MAX-LENGTH="255"/>
      <DATATYPE-DEFINITION-XHTML IDENTIFIER="dt-x" LONG-NAME="XHTML"/>
    </DATATYPES>
    <SPEC-TYPES>
      <SPEC-OBJECT-TYPE IDENTIFIER="t-req" LONG-NAME="System Requirement">
        <SPEC-ATTRIBUTES>
          <ATTRIBUTE-DEFINITION-STRING IDENTIFIER="a-id" LONG-NAME="ReqIF.ForeignID"><TYPE><DATATYPE-DEFINITION-STRING-REF>dt-s</DATATYPE-DEFINITION-STRING-REF></TYPE></ATTRIBUTE-DEFINITION-STRING>
          <ATTRIBUTE-DEFINITION-XHTML IDENTIFIER="a-text" LONG-NAME="ReqIF.Text"><TYPE><DATATYPE-DEFINITION-XHTML-REF>dt-x</DATATYPE-DEFINITION-XHTML-REF></TYPE></ATTRIBUTE-DEFINITION-XHTML>
        </SPEC-ATTRIBUTES>
      </SPEC-OBJECT-TYPE>
      <SPEC-RELATION-TYPE IDENTIFIER="rt-der" LONG-NAME="derives from"/>
      <SPEC-RELATION-TYPE IDENTIFIER="rt-odd" LONG-NAME="mystery link"/>
      <SPECIFICATION-TYPE IDENTIFIER="st" LONG-NAME="Spec"/>
    </SPEC-TYPES>
    <SPEC-OBJECTS>
      <SPEC-OBJECT IDENTIFIER="o-1" LONG-NAME="Range"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE><VALUES>
        <ATTRIBUTE-VALUE-STRING THE-VALUE="R-1"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-id</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
        <ATTRIBUTE-VALUE-XHTML><DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>a-text</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
          <THE-VALUE><xhtml:div><xhtml:p>The sensor shall measure 0 to 10 bar.</xhtml:p></xhtml:div></THE-VALUE>
        </ATTRIBUTE-VALUE-XHTML>
      </VALUES></SPEC-OBJECT>
      <SPEC-OBJECT IDENTIFIER="o-2" LONG-NAME="Output"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE><VALUES>
        <ATTRIBUTE-VALUE-XHTML><DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>a-text</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
          <THE-VALUE><xhtml:div>Output 4-20 mA</xhtml:div></THE-VALUE></ATTRIBUTE-VALUE-XHTML>
      </VALUES></SPEC-OBJECT>
      <SPEC-OBJECT IDENTIFIER="o-3" LONG-NAME="Loose"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE><VALUES>
        <ATTRIBUTE-VALUE-XHTML><DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>a-text</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
          <THE-VALUE><xhtml:div>In no specification at all</xhtml:div></THE-VALUE></ATTRIBUTE-VALUE-XHTML>
      </VALUES></SPEC-OBJECT>
    </SPEC-OBJECTS>
    <SPEC-RELATIONS>
      <SPEC-RELATION IDENTIFIER="r1"><TYPE><SPEC-RELATION-TYPE-REF>rt-der</SPEC-RELATION-TYPE-REF></TYPE>
        <SOURCE><SPEC-OBJECT-REF>o-2</SPEC-OBJECT-REF></SOURCE><TARGET><SPEC-OBJECT-REF>o-1</SPEC-OBJECT-REF></TARGET></SPEC-RELATION>
      <SPEC-RELATION IDENTIFIER="r2"><TYPE><SPEC-RELATION-TYPE-REF>rt-odd</SPEC-RELATION-TYPE-REF></TYPE>
        <SOURCE><SPEC-OBJECT-REF>o-3</SPEC-OBJECT-REF></SOURCE><TARGET><SPEC-OBJECT-REF>o-1</SPEC-OBJECT-REF></TARGET></SPEC-RELATION>
    </SPEC-RELATIONS>
    <SPECIFICATIONS>
      <SPECIFICATION IDENTIFIER="s1" LONG-NAME="First spec"><TYPE><SPECIFICATION-TYPE-REF>st</SPECIFICATION-TYPE-REF></TYPE>
        <CHILDREN><SPEC-HIERARCHY IDENTIFIER="sh1"><OBJECT><SPEC-OBJECT-REF>o-1</SPEC-OBJECT-REF></OBJECT>
          <CHILDREN><SPEC-HIERARCHY IDENTIFIER="sh2"><OBJECT><SPEC-OBJECT-REF>o-2</SPEC-OBJECT-REF></OBJECT></SPEC-HIERARCHY></CHILDREN>
        </SPEC-HIERARCHY></CHILDREN>
      </SPECIFICATION>
      <SPECIFICATION IDENTIFIER="s2" LONG-NAME="Second spec"><TYPE><SPECIFICATION-TYPE-REF>st</SPECIFICATION-TYPE-REF></TYPE>
        <CHILDREN><SPEC-HIERARCHY IDENTIFIER="sh3"><OBJECT><SPEC-OBJECT-REF>o-2</SPEC-OBJECT-REF></OBJECT></SPEC-HIERARCHY></CHILDREN>
      </SPECIFICATION>
    </SPECIFICATIONS>
  </REQ-IF-CONTENT></CORE-CONTENT>
</REQ-IF>"""

NO_DOCUMENT_WARNING = "The information model has no document type; specification hierarchy not imported"


def without_document_types(api, project: str) -> list[str]:
    """Take every ``document: true`` type out of the project's model (as a customer's own model would be). Returns
    the keys that were removed."""
    cfg = api.get(f"/projects/{project}/config")["config"]
    removed = [t["key"] for t in cfg["item_types"] if t.get("document")]
    cfg["item_types"] = [t for t in cfg["item_types"] if not t.get("document")]
    for lt in cfg["link_types"]:
        for side in ("sources", "targets"):
            if lt.get(side):
                lt[side] = [k for k in lt[side] if k not in removed]
    api.put(f"/projects/{project}/config", {"config": cfg})
    return removed


@pytest.fixture
def plain(admin) -> str:
    """A project of the systems-engineering template whose model has no document type."""
    admin.post("/projects", {"key": "NODOC", "name": "No documents", "template": "systems_engineering"})
    assert without_document_types(admin, "NODOC") == ["specification"]
    return "NODOC"


def import_reqif(api, project, dry_run=True, content=REQIF, mapping=None, expect=200):
    data = {"dry_run": str(dry_run).lower()}
    if mapping:
        data["mapping"] = json.dumps(mapping)
    return api.post(f"/projects/{project}/import-reqif", data=data, expect=expect,
                    files={"file": ("items.reqif", io.BytesIO(content.encode()), "application/xml")})


MAPPING = {"relations": {"derives from": "derives_from"}}


# --- the model ------------------------------------------------------------------------------------------------------


def test_the_model_really_has_no_document_type(admin, plain):
    cfg = admin.get(f"/projects/{plain}/config")["config"]
    assert not [t for t in cfg["item_types"] if t.get("document")]
    assert new_item(admin, plain, "system_requirement", "Still works")["key"]  # items need no document


# --- 1. the assistant -----------------------------------------------------------------------------------------------


def documents_tool(api, project, monkeypatch, args=None) -> dict:
    model(monkeypatch, call("documents", args or {}), llm.Reply(content="."))
    out = api.post(f"/projects/{project}/assistant/threads/{thread_of(api, project)}/messages", {"text": "Documents?"})
    return json.loads(next(m["content"] for m in out["messages"] if m["role"] == "tool"))


def test_the_assistant_finds_no_documents_where_the_model_has_none_not_every_item(admin, plain, configured,  # noqa: F811
                                                                                   monkeypatch):
    for n in range(3):
        new_item(admin, plain, "system_requirement", f"Requirement {n}")
    new_item(admin, plain, "test_case", "A test case")
    answer = documents_tool(admin, plain, monkeypatch)
    assert answer["documents"] == []  # before the fix: all four items, each reported as a document
    assert "no document type" in answer["note"]
    # asking for one item as if it were a document is still refused, as before
    req = admin.get(f"/projects/{plain}/items?type=system_requirement")["items"][0]
    refused = documents_tool(admin, plain, monkeypatch, {"key": req["key"]})
    assert "is not a document" in json.dumps(refused) and "content" not in refused


def test_the_assistant_lists_only_documents_where_the_model_has_a_document_type(admin, project, configured,  # noqa: F811
                                                                                monkeypatch):
    spec = new_item(admin, project, "specification", "The specification")
    new_item(admin, project, "system_requirement", "Not a document")
    answer = documents_tool(admin, project, monkeypatch)
    assert [d["key"] for d in answer["documents"]] == [spec["key"]] and "note" not in answer


# --- 2. ReqIF import without a document type -------------------------------------------------------------------------


def test_reqif_into_a_model_without_a_document_type_imports_the_objects_and_skips_the_hierarchy(admin, plain):
    dry = import_reqif(admin, plain, mapping=MAPPING)
    assert dry["applied"] is False and dry["summary"]["created"] == 3 and dry["summary"]["links"] == 1
    assert dry["warnings"].count(NO_DOCUMENT_WARNING) == 1  # two SPECIFICATIONS in the file, one warning
    assert admin.get(f"/projects/{plain}/items")["total"] == 0  # a dry run writes nothing

    res = import_reqif(admin, plain, dry_run=False, mapping=MAPPING)
    assert res["applied"] is True and res["summary"]["created"] == 3 and res["summary"]["skipped"] == 0
    assert res["warnings"] == [NO_DOCUMENT_WARNING]
    items = admin.get(f"/projects/{plain}/items")["items"]
    assert sorted(i["title"] for i in items) == ["Loose", "Output", "Range"]
    assert {i["type_key"] for i in items} == {"system_requirement"}  # every object, also the one in no specification
    by_title = {i["title"]: i for i in items}

    # the hierarchy is dropped: nothing became a document, nothing is nested (o-2 sat below o-1 in the file)
    assert not [i for i in items if i["title"] in ("First spec", "Second spec")]
    assert all(link["type"] == "derives_from" for i in items for link in links_of(admin, plain, i["key"]))

    # a SPEC-RELATION whose type maps to a link type is imported, one whose type maps to none is left out
    assert links_of(admin, plain, by_title["Output"]["key"]) == [
        {"type": "derives_from", "direction": "outgoing", "other": by_title["Range"]["key"]}]
    assert links_of(admin, plain, by_title["Range"]["key"]) == [
        {"type": "derives_from", "direction": "incoming", "other": by_title["Output"]["key"]}]
    assert links_of(admin, plain, by_title["Loose"]["key"]) == []  # "mystery link" has no mapping: nothing created

    # the identity of each object is kept as an external reference
    refs = admin.get(f"/projects/{plain}/items/{by_title['Range']['key']}/external-refs")
    assert [(r["system"], r["external_id"]) for r in refs] == [("reqif", "o-1")]


def links_of(api, project, key) -> list[dict]:
    return [{"type": r["type"], "direction": r["direction"], "other": r["other"]["key"]}
            for r in api.get(f"/projects/{project}/items/{key}/links")]


def test_a_second_import_of_the_same_file_updates_and_does_not_duplicate(admin, plain):
    import_reqif(admin, plain, dry_run=False, mapping=MAPPING)
    again = import_reqif(admin, plain, dry_run=False, mapping=MAPPING)
    assert again["summary"]["created"] == 0 and again["summary"]["updated"] == 0 and again["summary"]["links"] == 0
    assert again["summary"]["unchanged"] == 3
    changed = import_reqif(admin, plain, dry_run=False, mapping=MAPPING,
                           content=REQIF.replace("0 to 10 bar", "0 to 16 bar"))
    assert changed["summary"]["created"] == 0 and changed["summary"]["updated"] == 1
    items = admin.get(f"/projects/{plain}/items")
    assert items["total"] == 3  # no duplicate, however often it is imported
    first = next(i for i in items["items"] if i["title"] == "Range")
    assert "16 bar" in admin.get(f"/projects/{plain}/items/{first['key']}")["description"]
    refs = admin.get(f"/projects/{plain}/items/{first['key']}/external-refs")
    assert len(refs) == 1 and refs[0]["system"] == "reqif"


def test_the_same_file_in_a_model_with_a_document_type_builds_the_specifications_and_does_not_warn(admin, project):
    res = import_reqif(admin, project, dry_run=False, mapping=MAPPING)
    assert NO_DOCUMENT_WARNING not in res["warnings"]
    specs = admin.get(f"/projects/{project}/items?type=specification")["items"]
    assert sorted(s["title"] for s in specs) == ["First spec", "Second spec"]
    assert res["summary"]["created"] == 3 + 2
