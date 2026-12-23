"""Item labels: a PDF with a QR code, key, title, type and chosen fields per item; the QR encodes the item's address
(the key without a public URL); the whole request is checked before anything is drawn; lines of projects the reader
cannot read are never printed (docs/12)."""

from __future__ import annotations

import base64
import re
import zlib

import pytest

from almlight.core.config import get_settings
from almlight.modules.io import labels
from tests.conftest import new_item

DE = {"Accept-Language": "de-DE,de;q=0.9,en;q=0.8"}
SECRET_TITLE = "Confidential fixture in the other project"


def pdf_streams(pdf: bytes) -> str:
    """The page content of a PDF as text (ReportLab writes ASCII85 + Flate); plain text such as a key is readable."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        data = m.group(1).strip()
        try:
            out.append(zlib.decompress(base64.a85decode(data.removesuffix(b"~>"))).decode("latin-1"))
        except (ValueError, zlib.error):
            out.append(data.decode("latin-1"))
    return "\n".join(out)


def pages(pdf: bytes) -> int:
    return len(re.findall(rb"/Type /Page(?!s)", pdf))


def printed_keys(pdf: bytes) -> list[str]:
    """The keys drawn on the pages, in order (the key is set in a core font, so it is plain text)."""
    return re.findall(r"\(([A-Z0-9]+-\d+)\) Tj", pdf_streams(pdf))


def printing(api, project, expect=200, headers=None, **body):
    body.setdefault("layout", "a4_3x8")
    return api.post(f"/projects/{project}/labels.pdf", body, expect=expect, headers=headers)


@pytest.fixture
def captured(monkeypatch):
    """The labels the endpoint draws (key, project, title, lines, payload), next to the PDF."""
    seen: list[labels.Label] = []
    real = labels.render_pdf

    def spy(items, layout):
        seen[:] = items
        return real(items, layout)

    monkeypatch.setattr(labels, "render_pdf", spy)
    return seen


def parts(c, project, n, prefix="Part"):
    return [new_item(c, project, "system_element", f"{prefix} {i}", fields={"level": "component"})["key"]
            for i in range(n)]


# --- n keys, n labels ------------------------------------------------------------------------------------------------


def test_n_keys_give_n_labels_on_the_pages_of_the_layout(team, project, captured):
    c = team["contributor"]
    keys = parts(c, project, 25)
    for layout, n_pages in (("a4_3x8", 2), ("a4_2x5", 3), ("roll_62mm", 25), ("25x50", 25)):
        res = printing(c, project, keys=keys, layout=layout)
        assert res.headers["content-type"] == "application/pdf" and res.content[:5] == b"%PDF-"
        assert pages(res.content) == n_pages, layout
        assert printed_keys(res.content) == keys, layout
        assert [x.key for x in captured] == keys
    one = printing(c, project, keys=keys[:24])
    assert pages(one.content) == 1  # a sheet of 24 is exactly full
    assert 'filename="PX-labels-' in one.headers["content-disposition"]


def test_a_label_carries_key_title_type_and_the_chosen_fields(team, project, captured):
    c = team["contributor"]
    req = new_item(c, project, "system_requirement", "The pump shall run dry for 10 minutes",
                   fields={"priority": "must"})
    printing(c, project, keys=[req["key"].lower()], fields=["priority", "supplier"])  # keys are not case sensitive
    (label,) = captured
    assert (label.key, label.title, label.type_label) == (req["key"], req["title"], "System Requirement")
    assert label.lines == ("Priority: Must",)  # the field this item's type has and that has a value
    assert label.payload == req["key"]
    printing(c, project, keys=[req["key"]], fields=["priority"], headers=DE)
    assert captured[0].lines == ("Priorität: Muss",) and captured[0].type_label == "Systemanforderung"


def test_a_long_title_is_shortened_and_every_layout_draws(team, project, captured):
    c = team["contributor"]
    long = new_item(c, project, "system_element", " ".join(["Housing"] * 60), fields={"level": "component"})
    for layout in labels.STOCKS:
        res = printing(c, project, keys=[long["key"]], layout=layout, fields=["part_number", "supplier", "level"])
        assert pages(res.content) == 1
    from reportlab.pdfbase.pdfmetrics import stringWidth

    lines = labels._wrap(long["title"], "Helvetica", 7, 80, 3)
    assert len(lines) == 3 and lines[-1].endswith(labels.ELLIPSIS)
    assert all(stringWidth(x, "Helvetica", 7) <= 80 for x in lines)
    assert labels._wrap("Short title", "Helvetica", 7, 80, 3) == ["Short title"]
    assert all(stringWidth(x, "Helvetica", 7) <= 30 for x in labels._wrap("A" * 80, "Helvetica", 7, 30, 3))


# --- what the QR code encodes ----------------------------------------------------------------------------------------


def test_the_qr_encodes_the_item_address_or_the_bare_key(team, project, captured, monkeypatch):
    c = team["contributor"]
    key = parts(c, project, 1)[0]
    settings = get_settings()
    monkeypatch.setattr(settings, "public_url", None)
    assert labels.qr_payload("PX", key, "PX") == key
    printing(c, project, keys=[key])
    assert captured[0].payload == key
    monkeypatch.setattr(settings, "public_url", "https://alm.example.com/")
    assert labels.qr_payload("PX", key, "PX") == f"https://alm.example.com/p/PX/items/{key}"
    printing(c, project, keys=[key])
    assert captured[0].payload == f"https://alm.example.com/p/PX/items/{key}"
    # an item of another project, without a public URL, is written as a link reference
    monkeypatch.setattr(settings, "public_url", "")
    assert labels.qr_payload("OTH", "SE-1", "PX") == "OTH:SE-1"


def test_the_qr_code_is_drawn_for_every_label(team, project):
    c = team["contributor"]
    keys = parts(c, project, 3)
    one = printing(c, project, keys=keys[:1], layout="roll_62mm").content
    three = printing(c, project, keys=keys, layout="roll_62mm").content
    # a QR code is a block of filled squares: three labels draw about three times as many as one
    assert pdf_streams(three).count(" re") >= 3 * pdf_streams(one).count(" re") - 6 > 100


# --- a structure ------------------------------------------------------------------------------------------------------


def contain(c, project, source, target, qty=1):
    return c.post(f"/projects/{project}/links", {"type": "contains", "source": source, "target": target,
                                                 "attributes": {"quantity": qty}}, expect=201)


def test_bom_root_prints_the_root_and_every_element_once(team, project, captured):
    c = team["contributor"]
    top, a, b, shared, loose = parts(c, project, 5)
    contain(c, project, top, a, 2)
    contain(c, project, top, b)
    contain(c, project, a, shared, 4)
    contain(c, project, b, shared, 1)  # the same part on two branches
    res = printing(c, project, bom_root=top)
    assert printed_keys(res.content) == [top, a, shared, b]  # in structure order, each once
    assert loose not in printed_keys(res.content)
    leaf = printing(c, project, bom_root=shared)
    assert printed_keys(leaf.content) == [shared]  # an element without lines: itself


def test_lines_of_a_project_the_reader_cannot_read_are_never_printed(admin, make_user, captured):
    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    only_a, _ = make_user("contributor", "AAA", "ann")
    both, bob = make_user("contributor", "AAA", "bob")
    admin.put("/projects/BBB/members", {"user_id": bob["id"], "role": "viewer"})
    top, own = parts(admin, "AAA", 2)
    parts(admin, "BBB", 3, "Filler")  # so that no key of BBB below is also a key of AAA
    other =new_item(admin, "BBB", "system_element", SECRET_TITLE, fields={"level": "component"})["key"]
    below = new_item(admin, "BBB", "system_element", "Below the hidden one", fields={"level": "component"})["key"]
    contain(admin, "AAA", top, own)
    contain(admin, "AAA", top, f"BBB:{other}")
    admin.post("/projects/BBB/links", {"type": "contains", "source": other, "target": below,
                                       "attributes": {"quantity": 1}}, expect=201)

    res = printing(only_a, "AAA", bom_root=top)
    assert printed_keys(res.content) == [top, own] and pages(res.content) == 1
    assert [x.key for x in captured] == [top, own]
    assert SECRET_TITLE.encode() not in res.content and "BBB" not in pdf_streams(res.content)
    assert SECRET_TITLE not in str(captured) and "BBB" not in str(captured)

    full = printing(both, "AAA", bom_root=top)  # a reader of both projects gets the whole structure
    assert [(x.project, x.key) for x in captured] == [("AAA", top), ("AAA", own), ("BBB", other), ("BBB", below)]
    assert printed_keys(full.content) == [top, own, other, below]
    assert captured[2].payload == f"BBB:{other}"  # no public URL: a reference, not a key that means nothing here

    # keys are those of the project in the URL: an item of the other project is unknown there
    gone = printing(only_a, "AAA", keys=[other], expect=422)
    assert gone["error"]["code"] == "validation_failed" and SECRET_TITLE not in str(gone)
    printing(only_a, "BBB", keys=[other], expect=404)


# --- a query ----------------------------------------------------------------------------------------------------------


def test_a_query_prints_what_the_item_list_shows(team, project, captured):
    c = team["contributor"]
    reqs = [new_item(c, project, "system_requirement", f"Req {i}")["key"] for i in range(3)]
    parts(c, project, 2)
    printing(c, project, query="type:system_requirement")
    assert sorted(x.key for x in captured) == sorted(reqs)
    printing(c, project, query=f"{reqs[0]}")
    assert [x.key for x in captured] == [reqs[0]]
    printing(c, project, query={"types": ["system_requirement"], "q": "Req 2"})  # the item list's own filter
    assert [x.key for x in captured] == [reqs[2]]
    printing(c, project, query={"types": ["system_element"]})
    assert len(captured) == 2
    printing(c, project, query="type:no_such_type", expect=422)  # a query the item list does not understand
    printing(c, project, query='state:"never reached"', expect=422)  # selects nothing: no empty sheet


# --- refusals ---------------------------------------------------------------------------------------------------------


def test_an_unknown_key_refuses_the_whole_request(team, project, captured):
    c = team["contributor"]
    good = parts(c, project, 2)
    res = c.c.post(f"/api/v1/projects/{project}/labels.pdf", json={"keys": [*good, "SE-999", "NOPE-1"]})
    assert res.status_code == 422 and res.headers["content-type"].startswith("application/json")
    assert not res.content.startswith(b"%PDF") and captured == []  # nothing was drawn
    assert "SE-999" in res.json()["error"]["message"] and "nothing was printed" in res.json()["error"]["message"]
    german = c.c.post(f"/api/v1/projects/{project}/labels.pdf", json={"keys": ["SE-999"]}, headers=DE)
    assert "nichts gedruckt" in german.json()["error"]["message"]
    gone = new_item(c, project, "system_element", "Deleted", fields={"level": "component"})["key"]
    team["manager"].delete(f"/projects/{project}/items/{gone}")
    printing(c, project, keys=[gone], expect=422)  # a deleted item has no label


def test_more_than_1000_labels_are_refused(team, project, captured):
    c = team["contributor"]
    key = parts(c, project, 1)[0]
    many = [f"SE-{i}" for i in range(1, 1002)]
    res = printing(c, project, keys=many, expect=422)
    assert "at most 1000 labels" in res["error"]["message"] and captured == []
    assert "höchstens 1000 Etiketten" in printing(c, project, keys=many, expect=422, headers=DE)["error"]["message"]
    many = [key] * 1001  # repeated keys collapse: that is one label, not too many
    printing(c, project, keys=many)
    assert [x.key for x in captured] == [key]
    assert labels.MAX_LABELS == 1000
    printing(c, project, keys=[], expect=422)


def test_more_than_1000_elements_in_a_structure_are_refused(team, project, monkeypatch):
    c = team["contributor"]
    top, a, b = parts(c, project, 3)
    contain(c, project, top, a)
    contain(c, project, top, b)
    monkeypatch.setattr(labels, "MAX_LABELS", 2)
    res = printing(c, project, bom_root=top, expect=422)
    assert "the structure has 3" in res["error"]["message"]
    printing(c, project, bom_root=a)  # two or fewer is fine


def test_invalid_requests_are_refused(team, project):
    c = team["contributor"]
    key = parts(c, project, 1)[0]
    printing(c, project, keys=[key], layout="a3_9x9", expect=422)
    printing(c, project, keys=[key], fields=["no_such_field"], expect=422)
    printing(c, project, keys=[key], fields=["description"], expect=422)  # a built-in property is not a model field
    printing(c, project, keys=[key], fields=["level", "supplier", "part_number", "discipline"], expect=422)
    printing(c, project, expect=422)  # nothing to print
    printing(c, project, keys=[key], query="type:system_element", expect=422)  # two sources
    printing(c, project, keys=[key], view="mechanical", expect=422)  # a view belongs to a structure
    printing(c, project, keys=[key], colour="red", expect=422)  # unknown parameters are not ignored
    printing(c, project, bom_root="SE-999", expect=404)
    printing(c, project, bom_root=key, view="no_such_view", expect=422)
    assert printing(c, project, keys=[key], fields=["level", "level"]).content[:4] == b"%PDF"  # repeated: once


def test_a_text_field_cannot_be_printed(team, project):
    c = team["contributor"]
    key = new_item(c, project, "system_requirement", "A requirement")["key"]
    cfg = team["manager"].get(f"/projects/{project}/config")["config"]
    types = {t["key"]: t for t in cfg["item_types"]}
    types["system_requirement"]["fields"].append({"key": "remark", "label": "Remark", "type": "text"})
    team["manager"].put(f"/projects/{project}/config", {"config": cfg})
    res = printing(c, project, keys=[key], fields=["remark"], expect=422)
    assert "cannot be printed" in res["error"]["message"]


def test_who_may_print(team, project, anon, make_user):
    key = parts(team["contributor"], project, 1)[0]
    assert printing(team["viewer"], project, keys=[key]).content[:4] == b"%PDF"  # printing only reads
    outsider, _ = make_user()
    assert printing(outsider, project, keys=[key], expect=404)["error"]["code"] == "not_found"
    assert printing(anon, project, keys=[key], expect=401)["error"]["code"] == "unauthorized"
    printing(team["viewer"], "NOPE", keys=[key], expect=404)


def test_bom_root_follows_the_named_structure_view(team, project):
    c = team["contributor"]  # the systems engineering template defines the views engineering (default) and manufacturing
    top, design, built = parts(c, project, 3)
    contain(c, project, top, design)
    c.post(f"/projects/{project}/links", {"type": "assembled_from", "source": top, "target": built,
                                          "attributes": {"quantity": 1}}, expect=201)
    assert printed_keys(printing(c, project, bom_root=top).content) == [top, design]  # the first view is the default
    assert printed_keys(printing(c, project, bom_root=top, view="manufacturing").content) == [top, built]
    assert "not a structure view" in printing(c, project, bom_root=top, view="service", expect=422)["error"]["message"]


# --- a title typed to be slow --------------------------------------------------------------------------------------


def _old_wrap(text, font, size, width, max_lines):
    """The word breaking as it was before the bisection (one measurement per character): the reference for the result."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    def short(t):
        if stringWidth(t, font, size) <= width:
            return t
        while t and stringWidth(t + labels.ELLIPSIS, font, size) > width:
            t = t[:-1]
        return t.rstrip() + labels.ELLIPSIS

    lines, current = [], ""
    for word in re.sub(r"\s+", " ", text).strip().split(" "):
        trial = f"{current} {word}".strip()
        if stringWidth(trial, font, size) <= width:
            current = trial
            continue
        if current:
            lines.append(current)
            current = ""
        while stringWidth(word, font, size) > width and len(word) > 1:
            cut = len(word) - 1
            while cut > 1 and stringWidth(word[:cut], font, size) > width:
                cut -= 1
            lines.append(word[:cut])
            word = word[cut:]
        current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        kept = lines[:max_lines]
        kept[-1] = short(kept[-1] + " " + " ".join(lines[max_lines:]))
        return kept
    return lines


@pytest.mark.parametrize("text", ["W" * 500, "x" * 500, "ab " * 150, "Housing " * 60, "Gehäuse-Dichtung" * 30,
                                  "i" * 400 + " " + "M" * 400, "short", "A" * 80, ""])
def test_word_breaking_gives_the_same_lines_as_before_for_everything_that_was_legible(text):
    for width in (30, 80, 140):
        assert labels._wrap(text, "Helvetica", 7, width, 3) == _old_wrap(text, "Helvetica", 7, width, 3)


def test_a_very_long_title_without_spaces_costs_a_bounded_number_of_measurements(monkeypatch):
    import reportlab.pdfbase.pdfmetrics as pdfmetrics

    calls = []
    real = pdfmetrics.stringWidth

    def counting(text, font, size, *a, **kw):
        calls.append(len(text))
        return real(text, font, size, *a, **kw)

    monkeypatch.setattr(pdfmetrics, "stringWidth", counting)
    for title in ("W" * 500, "W" * 100_000):
        calls.clear()
        lines = labels._wrap(title, "Helvetica", 7, 80, 3)
        assert len(lines) == 3 and lines[-1].endswith(labels.ELLIPSIS)
        assert len(calls) < 60 and sum(calls) < 6_000          # the same for 500 characters and for 100,000
    calls.clear()
    assert labels._short("x" * 100_000, "Helvetica", 7, 80).endswith(labels.ELLIPSIS)
    assert len(calls) < 40 and sum(calls) < 10_000


def test_a_thousand_labels_with_hostile_titles_are_drawn_in_bounded_time():
    import time

    hostile = [labels.Label(key=f"SE-{n}", project="PX", title="W" * 500, type_label="Element" * 40,
                            lines=("Part number: " + "M" * 500,) * 3, payload=f"PX:SE-{n}") for n in range(1000)]
    for layout in ("25x50", "a4_3x8"):
        started = time.monotonic()
        pdf = labels.render_pdf(hostile, layout)
        assert time.monotonic() - started < 40 and pdf.startswith(b"%PDF")
