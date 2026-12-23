"""Information classification: the rules that close the gaps of a first version - values no level knows fail closed,
an old snapshot is stamped with today's values too, a comment in an XMI file cannot be broken out of, translations are
checked like the source, a file name in another script is a download and not an error, and an imported archive carries a
normalised model (docs/09, ADR-0050)."""

from __future__ import annotations

import io
import json
import re
import zipfile

import pytest
from conftest import new_item
from sqlalchemy import select, text

from almlight.modules.audit.models import AuditEntry
from tests.test_erp_handover import machine
from tests.test_marking import KEYS, bind_field, disposition_name, fetch, marked_actions, set_marking

# --- values that are no level: fail closed ---------------------------------------------------------------------------


def write_value(db, item_key, value):
    """Store a value in an item's marking field the way no form would."""
    db.execute(text("update items set fields = jsonb_set(fields, '{marking}', cast(:v as jsonb)) where key = :k"),
               {"k": item_key, "v": json.dumps(value)})
    db.commit()


def test_a_stored_value_that_is_no_level_marks_as_the_highest_in_sql_and_in_python(team, project, admin, db):
    bind_field(admin, project)
    c = team["contributor"]
    spec = new_item(c, project, "specification", "Spec")["key"]
    odd = new_item(c, project, "system_requirement", "Odd", parent=spec)["key"]
    set_marking(team["manager"], project, "internal")
    assert fetch(c, f"/projects/{project}/export.csv").headers["x-ariadne-marking"] == "internal"
    for value in ("top-secret-ish", 7, ["a"], True):
        write_value(db, odd, value)
        for url in (f"/projects/{project}/export.csv",                       # SQL: the aggregate over the items
                    f"/projects/{project}/items/{spec}/export.pdf"):         # Python: the values of a snapshot
            r = fetch(c, url)
            assert r.headers["x-ariadne-marking"] == "strictly_confidential", (value, url)
            # the stored text never reaches a header or a file name
            assert disposition_name(r).startswith("STRICTLY-CONFIDENTIAL_") and "secret" not in str(r.headers).lower()
    assert marked_actions(admin, project)[0]["details"]["from_items"] is True


def test_an_empty_value_is_no_marking(team, project, admin, db):
    bind_field(admin, project)
    c = team["contributor"]
    spec = new_item(c, project, "specification", "Spec")["key"]
    odd = new_item(c, project, "system_requirement", "Odd", parent=spec)["key"]
    for value in ("", None, [], {}):
        write_value(db, odd, value)
        assert "x-ariadne-marking" not in fetch(c, f"/projects/{project}/export.csv").headers, value
        assert "x-ariadne-marking" not in fetch(c, f"/projects/{project}/items/{spec}/export.pdf").headers, value


def test_an_unknown_default_marking_stamps_as_the_highest_level_and_not_as_its_own_text(team, project, admin, db):
    db.execute(text("update projects set marking = 'weird\"\\n' where key = :k"), {"k": project})
    db.commit()
    r = fetch(team["contributor"], f"/projects/{project}/export.csv")
    assert r.headers["x-ariadne-marking"] == "strictly_confidential" and "weird" not in str(r.headers)


# --- an old snapshot is stamped with today's values as well ------------------------------------------------------------


def test_a_baseline_export_carries_the_higher_of_the_baselined_and_the_current_values(team, project, admin):
    bind_field(admin, project)
    c = team["contributor"]
    spec = new_item(c, project, "specification", "Spec")["key"]
    req = new_item(c, project, "system_requirement", "R", parent=spec, fields={"marking": "confidential"})["key"]
    bl = admin.post(f"/projects/{project}/baselines", {"name": "B1", "scope": spec})
    url = f"/projects/{project}/items/{spec}/export.pdf?baseline={bl['id']}"
    assert fetch(c, url).headers["x-ariadne-marking"] == "confidential"
    # raised since the baseline: the file is given out now, so today's value counts
    c.patch(f"/projects/{project}/items/{req}", {"fields": {"marking": "strictly_confidential"}})
    assert fetch(c, url).headers["x-ariadne-marking"] == "strictly_confidential"
    # lowered since: the baseline still shows the old, higher value, and that is in the file
    c.patch(f"/projects/{project}/items/{req}", {"fields": {"marking": "public"}})
    assert fetch(c, url).headers["x-ariadne-marking"] == "confidential"
    # a baseline that never held a marked item, and an item that is not marked today: nothing is stamped
    c.patch(f"/projects/{project}/items/{req}", {"fields": {"marking": ""}})
    other = new_item(c, project, "specification", "Other")["key"]
    bl2 = admin.post(f"/projects/{project}/baselines", {"name": "B2", "scope": other})
    assert "x-ariadne-marking" not in fetch(c, f"/projects/{project}/items/{other}/export.pdf?baseline={bl2['id']}").headers


# --- the comment of an XMI file cannot be broken out of --------------------------------------------------------------


NASTY = 'Do not pass on --- <!DOCTYPE x [<!ENTITY a "b">]> -- -->'


def test_the_xmi_comment_survives_a_level_text_that_tries_to_close_it(team, project, admin):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    for level in cfg["markings"]:
        if level["key"] == "confidential":
            level["text"] = NASTY
    admin.put(f"/projects/{project}/config", cfg)
    set_marking(team["manager"], project, "confidential")
    new_item(team["contributor"], project, "system_requirement", "R")
    r = fetch(team["contributor"], f"/projects/{project}/connectors/ea/export.xmi")
    assert r.status_code == 200
    prolog = r.content.split(b"<xmi:XMI")[0]
    comments = re.findall(rb"<!--(.*?)-->", prolog, re.S)
    assert len(comments) == 1 and b"--" not in comments[0] and b"<" not in comments[0] and b">" not in comments[0]
    assert not comments[0].rstrip().endswith(b"-") and b"<!DOCTYPE" not in prolog
    import xml.etree.ElementTree as ET

    ET.fromstring(r.content)  # still well-formed XML


def test_comment_text_helper_leaves_nothing_that_ends_a_comment():
    from almlight.modules.connectors.ea import _comment_text

    for raw in ("a---b", "a--", "--->", "x -- y", "<!--", "end-", "a\nb\x00c"):
        out = _comment_text(raw)
        assert "--" not in out and not out.endswith("-") and "<" not in out and ">" not in out
        assert not any(ord(ch) < 32 for ch in out)


def put_ascii_json(api, url, body):
    """A PUT whose JSON escapes every non-ASCII character (a lone surrogate can only travel as an escape): 422."""
    return api.put(url, expect=422, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"})


def test_comment_text_helper_removes_what_xml_1_0_does_not_allow():
    import xml.etree.ElementTree as ET

    from almlight.modules.connectors.ea import _comment_text

    raw = "Confidential\ufffe\uffff \ud800 x\udfff y \U0001f512 ok"  # FFFE, FFFF, lone surrogates; an emoji is fine
    out = _comment_text(raw)
    assert out == "Confidential  x y \U0001f512 ok"
    assert not any(0xD800 <= ord(ch) <= 0xDFFF or ord(ch) in (0xFFFE, 0xFFFF) for ch in out)
    ET.fromstring(f"<!-- {out} --><a/>".encode())  # a parser that follows the XML 1.0 character rule accepts it


@pytest.mark.parametrize("bad", ["a\ufffeb", "a\uffffb", "a\udfffb"])
def test_a_label_or_text_of_a_level_with_a_character_xml_forbids_is_refused(admin, project, bad):
    for field in ("label", "text"):
        cfg = admin.get(f"/projects/{project}/config")["config"]
        cfg["markings"][1][field] = bad
        res = put_ascii_json(admin, f"/projects/{project}/config", cfg)
        # a lone surrogate is already refused by the parser of the text itself; the others by the level's own check
        assert "one line of plain text" in json.dumps(res) or "valid string" in json.dumps(res), (field, res)


def test_the_reqif_header_comment_is_cleaned_of_characters_xml_forbids(admin, project, db):
    import xml.etree.ElementTree as ET

    from sqlalchemy import select

    from almlight.modules.identity.models import User
    from almlight.modules.io import reqif
    from almlight.modules.projects.marking import Stamp
    from almlight.modules.projects.models import Project

    pr = db.execute(select(Project).where(Project.key == project)).scalar_one()
    me = db.execute(select(User).where(User.username == "admin")).scalar_one()
    stamp = Stamp(key="high", label="High", text="High\ufffe\uffff level", color="red", hex="#ff0000", rank=1)
    xml, _ = reqif.build_reqif(db, pr, None, viewer=me, marking=stamp)
    root = ET.fromstring(xml)  # the parser enforces the XML 1.0 character rule
    comment = next(e.text for e in root.iter() if e.tag.endswith("COMMENT"))
    assert comment == "High level [high]"
    from almlight.core import xmltext

    assert xmltext.clean("a\tb\n\x00\x0b\ud800\ufffe\U0001f512") == "a\tb\n\U0001f512"


# --- the translations of a level are checked like its text -------------------------------------------------------------


@pytest.mark.parametrize("word,why", [("Line\nbreak", "control"), ("x" * 41, "long"), ("   ", "blank"), ("a\x07b", "bell"),
                                      ("a\ufffeb", "not XML"), ("a\uffffb", "not XML"), ("a\ud800b", "surrogate")])
def test_a_translation_of_a_level_is_one_line_and_not_longer_than_the_source_may_be(admin, project, word, why):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["translations"] = {**cfg.get("translations", {}), "de": {**cfg.get("translations", {}).get("de", {}),
                                                                 "Confidential": word}}
    res = put_ascii_json(admin, f"/projects/{project}/config", cfg)
    assert "translation of the marking 'confidential'" in json.dumps(res), why


def test_a_translation_of_the_long_text_may_be_as_long_as_the_text_but_not_longer(admin, project):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    de = cfg["translations"]["de"]
    de["Strictly confidential - do not pass on"] = "ä" * 120
    admin.put(f"/projects/{project}/config", cfg)
    de["Strictly confidential - do not pass on"] = "ä" * 121
    res = admin.put(f"/projects/{project}/config", cfg, expect=422)
    assert "at most 120" in json.dumps(res)


# --- a file name in another script is a download, and nothing is audited for a response that cannot be built -----------


def test_disposition_of_a_plain_name_is_what_it_always_was_and_of_another_script_carries_filename_star():
    from almlight.modules.projects.marking import disposition

    assert disposition("PX-2026.csv") == 'attachment; filename="PX-2026.csv"'
    d = disposition("CONFIDENTIAL_PX-测试.zip")
    assert d.startswith('attachment; filename="CONFIDENTIAL_PX-__.zip"; filename*=UTF-8\'\'CONFIDENTIAL_PX-%E6%B5%8B')
    assert disposition('a"b\\c.csv') == 'attachment; filename="a_b_c.csv"; filename*=UTF-8\'\'a%22b%5Cc.csv'


def test_a_marked_export_with_a_title_in_another_script_downloads(team, project, admin):
    set_marking(team["manager"], project, "confidential")
    spec = new_item(team["contributor"], project, "specification", "Spec")["key"]
    coll = team["reviewer"].post(f"/projects/{project}/collections", {"name": "测试 Ünïcode"}, expect=201)
    team["reviewer"].post(f"/projects/{project}/collections/{coll['id']}/documents", {"document": spec})
    r = fetch(team["reviewer"], f"/projects/{project}/collections/{coll['id']}/export.zip?format=pdf")
    assert r.status_code == 200 and r.headers["x-ariadne-marking"] == "confidential"
    assert "filename*=UTF-8''CONFIDENTIAL_" in r.headers["content-disposition"]
    zipfile.ZipFile(io.BytesIO(r.content)).testzip()
    assert len(marked_actions(admin, project)) == 1


def test_a_response_that_cannot_be_built_writes_no_audit_entry(team, project, admin, db):
    from almlight.modules.identity.models import User
    from almlight.modules.projects import marking
    from almlight.modules.projects.models import Project

    set_marking(team["manager"], project, "confidential")
    p = db.execute(select(Project).where(Project.key == project)).scalar_one()
    actor = db.execute(select(User).where(User.username == "admin")).scalar_one()
    before = db.execute(select(AuditEntry).where(AuditEntry.action == marking.AUDIT_EXPORT)).scalars().all()
    with pytest.raises(UnicodeEncodeError):  # a header the server cannot send: refused before anything is written
        marking.deliver(db, p, actor, b"x", "f.txt", "text/plain", kind="probe", stamp=marking.project_stamp(p),
                        extra={"X-Probe": "€"})
    db.rollback()
    after = db.execute(select(AuditEntry).where(AuditEntry.action == marking.AUDIT_EXPORT)).scalars().all()
    assert len(after) == len(before)


# --- an imported archive carries a normalised, validated model --------------------------------------------------------


def test_an_archive_whose_levels_lack_a_colour_imports_with_the_default_and_the_listing_works(admin, project):
    data = admin.get(f"/projects/{project}/archive")
    for level in data["project"]["config"]["markings"]:
        level.pop("color")
    admin.post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(json.dumps(data).encode()),
                                                           "application/json")}, data={"key": "CP"})
    listed = {p["key"]: p for p in admin.get("/projects")}
    assert [m["color"] for m in listed["CP"]["markings"]] == ["gray"] * 4
    assert [m["key"] for m in admin.get("/projects/CP")["markings"]] == KEYS


def test_an_archive_with_an_invalid_model_is_refused_and_creates_no_project(admin, project):
    data = admin.get(f"/projects/{project}/archive")
    data["project"]["config"]["semantics"]["marking_field"] = "no_such_field"
    res = admin.post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(json.dumps(data).encode()),
                                                                 "application/json")}, data={"key": "CQ"}, expect=422)
    assert "marking_field" in json.dumps(res)
    admin.get("/projects/CQ", expect=404)
    data = admin.get(f"/projects/{project}/archive")
    data["project"]["config"]["markings"][0]["color"] = "not-a-colour"
    admin.post("/projects/import-archive", files={"file": ("b.json", io.BytesIO(json.dumps(data).encode()),
                                                           "application/json")}, data={"key": "CR"}, expect=422)


# --- the handover of a routing: its operations are marked items too, and a huge number is no crash --------------------


def erp(api, project, route, root, **body):
    return api.c.post(f"/api/v1/projects/{project}/connectors/erp/{route}", json={"root": root, **body})


def test_the_marking_of_a_handover_counts_the_routing_operations(team, project, admin):
    bind_field(admin, project, types=("operation",))
    c = team["contributor"]
    w = machine(team, project, released=False)
    plain = erp(c, project, "export", w["m"], view="manufacturing", only_released=False)
    assert plain.status_code == 200 and "x-ariadne-marking" not in plain.headers
    c.patch(f"/projects/{project}/items/{w['o1']}", {"fields": {"marking": "confidential"}})
    marked = erp(c, project, "export", w["m"], view="manufacturing", only_released=False)
    assert marked.headers["x-ariadne-marking"] == "confidential"  # no part is marked: the operation raises it
    assert json.loads(zipfile.ZipFile(io.BytesIO(marked.content)).read("manifest.json"))["marking"]["key"] == \
        "confidential"
    # an operation that is not in the file does not mark it
    own = erp(c, project, "export", w["h"], only_released=False)
    assert "x-ariadne-marking" not in own.headers


def test_a_huge_operation_number_is_no_value_and_no_server_error(team, project):
    c = team["contributor"]
    w = machine(team, project, released=False)
    c.patch(f"/projects/{project}/items/{w['o2']}", {"fields": {"sequence": 10 ** 400}})
    for route in ("preview", "export"):
        r = erp(c, project, route, w["m"], view="manufacturing", only_released=False)
        assert r.status_code == 200, (route, r.text[:300])
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        files = {n: z.read(n) for n in z.namelist()}
    routing = files["routing.csv"].decode("utf-8-sig")
    # the operation with the unusable number sorts after the others and its number cell is empty
    assert routing.index("Press seals") < routing.index("Assemble pump")
    assert "e+" not in routing and "1" * 30 not in routing


def test_an_archive_import_applies_the_project_key_rule(admin, project):
    """The key reaches file names and the marking header: line breaks, non-Latin-1 text and a wrong shape are refused."""
    data = admin.get(f"/projects/{project}/archive")
    for key in ["a", "9ABC", "AB CD", "A" * 17, "AB\r\nX-Evil: 1", "ÄB", "ABΩ", "AB-CD", "", "   "]:
        res = admin.post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(json.dumps(data).encode()),
                                                                     "application/json")}, data={"key": key},
                         expect=422)
        assert "key" in json.dumps(res).lower(), (key, res)
    assert {p["key"] for p in admin.get("/projects")} == {project}
    # a valid key still imports (lower case is folded as it always was)
    admin.post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(json.dumps(data).encode()),
                                                           "application/json")}, data={"key": " ok1 "}, expect=200)
    assert "OK1" in {p["key"] for p in admin.get("/projects")}


def test_the_marking_header_never_carries_a_key_of_the_wrong_shape():
    from almlight.modules.projects.marking import Stamp

    def part(project):
        return Stamp(key="high", label="High", text="High", color="red", hex="#ff0000", rank=1, project=project)

    both = Stamp(key="high", label="x", text="x", color="red", hex="#ff0000", rank=1,
                 parts=(part("AAA"), part("A\r\nX-Evil: 1"), part("ÄB")))
    value = both.header_value
    assert value == "AAA=high, unknown=high, unknown=high"
    assert "\n" not in value and "\r" not in value and value.isascii()


def _item_with_forbidden_characters(admin, project, db):
    """A requirement whose title and description hold U+FFFF and U+0001 (written straight to the row: whatever an
    import or an old version left there)."""
    item = new_item(admin, project, "system_requirement", "Plain title")
    db.execute(text("UPDATE items SET title = :t, description = :d WHERE key = :k"),
               {"t": "Pump￿\x01 speed", "d": "<p>Keep\x01 it￿ up</p>", "k": item["key"]})
    db.commit()
    return item["key"]


def test_a_title_and_description_with_forbidden_characters_still_export_as_parsable_reqif(admin, project, db):
    import xml.etree.ElementTree as ET

    key = _item_with_forbidden_characters(admin, project, db)
    r = fetch(admin, f"/projects/{project}/reqif?format=reqif")
    assert r.status_code == 200
    root = ET.fromstring(r.content)  # the parser enforces the XML 1.0 character rule
    values = [e.attrib.get("THE-VALUE") for e in root.iter() if e.tag.endswith("ATTRIBUTE-VALUE-STRING")]
    assert "Pump speed" in values and not any(v and ("￿" in v or "\x01" in v) for v in values)
    texts = " ".join("".join(e.itertext()) for e in root.iter() if e.tag.endswith("THE-VALUE"))
    assert "Keep it up" in texts and key


def test_a_title_and_description_with_forbidden_characters_still_export_as_parsable_xmi(admin, project, db):
    from lxml import etree

    _item_with_forbidden_characters(admin, project, db)
    r = fetch(admin, f"/projects/{project}/connectors/ea/export.xmi")
    assert r.status_code == 200
    root = etree.fromstring(r.content)  # a strict parser
    names = [el.get("name") for el in root.iter() if el.get("name")]
    assert "Pump speed" in names
    docs = [el.get("documentation") for el in root.iter() if el.get("documentation")]
    assert any("Keep it up" in d for d in docs)
    assert b"\xef\xbf\xbf" not in r.content and b"\x01" not in r.content


def test_a_junit_export_with_forbidden_characters_in_a_case_name_still_parses(admin, project, db):
    import xml.etree.ElementTree as ET

    run = new_item(admin, project, "test_run", "Run ￿\x01 one")
    case = new_item(admin, project, "test_case", "Case")
    admin.post(f"/projects/{project}/test-runs/{run['key']}/selection?dry_run=false",
               {"source": "keys", "keys": [case["key"]]})
    db.execute(text("UPDATE items SET title = :t WHERE key = :k"), {"t": "Case￿\x01 name", "k": case["key"]})
    db.commit()
    r = fetch(admin, f"/projects/{project}/test-runs/{run['key']}/export-junit")
    assert r.status_code == 200
    ET.fromstring(r.content)
    assert b"\xef\xbf\xbf" not in r.content
