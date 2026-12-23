"""Rich text: canonical HTML, sanitising, conversions, embedded images and the rich round trips (Word, ReqIF,
spreadsheet, archive)."""

import base64
import io
import json
import zipfile

import pytest
from conftest import new_item
from docx import Document
from docx.oxml.ns import qn
from PIL import Image

from almlight.core import richtext as rt


def png(color=(14, 110, 118), size=(120, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


# --- the model ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("html", [
    '<p>Hello <strong><em>world</em></strong> and <a target="_blank" rel="x" href="https://x.org">link</a></p>',
    '<ul><li><p>a</p></li><li><p>b</p><ol start="1"><li><p>c</p></li></ol></li></ul>',
    '<table style="min-width:50px"><colgroup><col></colgroup><tbody><tr><th colspan="1"><p>H</p></th>'
    '<td colspan="2"><p>x</p></td></tr></tbody></table>',
    '<pre><code class="language-js">a &lt; b\nc</code></pre><p style="text-align: center">mid</p>',
    'text <b>bold</b><div>block</div>tail',
    '<p><span data-type="item-ref" data-key="SYS-1">SYS-1</span> ref</p>',
])
def test_canonical_is_idempotent(html):
    c = rt.canonical(html)
    assert c and rt.canonical(c) == c


def test_canonical_normalises_editor_output():
    tiptap = ('<p>A <em><strong>b</strong></em></p><ul><li><p>x</p></li></ul>'
              '<table style="min-width: 25px"><colgroup><col style="min-width: 25px"></colgroup><tbody><tr>'
              '<th colspan="1" rowspan="1"><p>H</p></th></tr></tbody></table>')
    markdown = rt.markdown_to_html("A ***b***\n\n- x\n\n| H |\n|---|")
    assert rt.canonical(tiptap) == markdown  # same content, same bytes — whatever produced it


def test_sanitising_removes_active_content():
    evil = ('<p onclick="x()">Hi<script>alert(1)</script><img src="javascript:alert(1)" onerror="x">'
            '<a href="javascript:alert(2)">bad</a><a href="https://ok.org" onmouseover="y">ok</a>'
            '<iframe src="https://evil"></iframe><img src="https://tracker.example/pixel.png"></p>'
            '<style>p{color:red}</style><svg><script>1</script></svg><object data="x"></object>')
    out = rt.canonical(evil)
    for bad in ("script", "onclick", "onerror", "onmouseover", "javascript:", "iframe", "style>", "svg", "object",
                "tracker"):
        assert bad not in out
    assert out == '<p>Hibad<a href="https://ok.org">ok</a></p>'


def test_markdown_and_plain_text_inputs():
    assert rt.normalize_input("**x** y") == "<p><strong>x</strong> y</p>"
    assert rt.normalize_input("line1\nline2\n\n- a\n- b") == "<p>line1 line2</p><ul><li><p>a</p></li><li><p>b</p></li></ul>"
    assert rt.plain_to_html("a < b\nc") == "<p>a &lt; b<br>c</p>"
    assert rt.normalize_input("") == "" and rt.normalize_input("<p> </p>") == ""


def test_text_markdown_and_diff_outputs():
    sha = "b" * 64
    html = rt.canonical(f'<h2>Head</h2><p>See <strong>bold</strong>, <a href="https://x.org">link</a> and '
                        f'<span data-type="item-ref" data-key="SYS-1">SYS-1</span>.</p><ul><li><p>a</p></li></ul>'
                        f'<img src="/api/v1/images/{sha}" alt="chart"><table><tbody><tr><th><p>H</p></th></tr>'
                        f'<tr><td><p>1</p></td></tr></tbody></table>')
    assert rt.to_text(html) == "Head\n\nSee bold, link and SYS-1.\n\n- a\n\n[image: chart]\n\nH\n1"
    assert rt.markdown_to_html(rt.to_markdown(html)) == html  # spreadsheet round trip is lossless
    diff = rt.html_diff("<p>The quick fox</p>", "<p>The <strong>slow</strong> fox</p>")
    assert "<ins><strong>slow</strong></ins>" in diff and "<del>quick</del>" in diff
    assert rt.content_hash("T", html) != rt.content_hash("T", html + "<p>x</p>")


# --- API ------------------------------------------------------------------------------------------------------


def test_item_texts_are_rich_and_images_are_stored(team, project, anon, make_user):
    c = team["contributor"]
    p = f"/projects/{project}"
    data_uri = "data:image/png;base64," + base64.b64encode(png()).decode()
    item = new_item(c, project, "system_requirement", "With picture",
                    description=f'<p>Look: <img src="{data_uri}" alt="sketch"></p><script>x</script>')
    assert "<script" not in item["description"] and "data:" not in item["description"]
    src = item["description"].split('src="')[1].split('"')[0]
    assert src.startswith("/api/v1/images/") and item["description"].startswith("<p>Look:</p><img ")
    path = src.removeprefix("/api/v1")  # the test client adds the API prefix
    img = c.get(path)
    assert img.headers["content-type"] == "image/png" and "immutable" in img.headers["cache-control"]
    assert anon.get(path, expect=401)
    outsider, _ = make_user()  # not a member of the project
    outsider.get(path, expect=404)
    team["viewer"].get(path)  # members (any role) can see images

    # Upload endpoint: images only, contributors only.
    up = c.post(f"{p}/images", files={"file": ("chart.png", io.BytesIO(png((200, 30, 30))), "image/png")}, expect=201)
    assert up["url"].startswith("/api/v1/images/") and up["width"] == 120
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    c.post(f"{p}/images", files={"file": ("x.svg", io.BytesIO(svg), "image/svg+xml")}, expect=415)
    c.post(f"{p}/images", files={"file": ("x.png", io.BytesIO(b"not an image"), "image/png")}, expect=415)
    team["viewer"].post(f"{p}/images", files={"file": ("v.png", io.BytesIO(png()), "image/png")}, expect=403)

    # Unchanged rich text does not create a version; a real change shows as an HTML diff.
    same = c.patch(f"{p}/items/{item['key']}", {"description": item["description"]})
    assert same["version"] == item["version"]
    changed = c.patch(f"{p}/items/{item['key']}", {"description": item["description"] + "<p>More <em>text</em></p>"})
    assert changed["version"] == "A.2" and changed["content_hash"] != item["content_hash"]
    diff = c.get(f"{p}/items/{item['key']}/diff?from=1&to=2")["changes"][0]
    assert diff["field"] == "description" and "<ins>" in diff["html_diff"]


def test_rich_word_export_and_round_trip(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    spec = new_item(c, project, "specification", "Rich spec")
    up = c.post(f"{p}/images", files={"file": ("plot.png", io.BytesIO(png()), "image/png")}, expect=201)
    rich = (f'<p>Range <strong>0-10 bar</strong> with <a href="https://example.org/ds">data sheet</a>.</p>'
            f'<ul><li><p>gauge</p></li><li><p>absolute</p></li></ul><img src="{up["url"]}" alt="plot">'
            f'<table><tbody><tr><th><p>Range</p></th><th><p>Accuracy</p></th></tr>'
            f'<tr><td><p>10 bar</p></td><td><p>0.1 %</p></td></tr></tbody></table>')
    r1 = new_item(c, project, "system_requirement", "Measure pressure", parent=spec["key"], description=rich)
    r2 = new_item(c, project, "system_requirement", "Plain", parent=spec["key"], description="Simple text.")

    pdf = c.get(f"{p}/items/{spec['key']}/export.pdf").content
    assert pdf.startswith(b"%PDF") and b"/Image" in pdf
    plain_docx = c.get(f"{p}/items/{spec['key']}/export.docx").content
    assert any(n.startswith("word/media/") for n in zipfile.ZipFile(io.BytesIO(plain_docx)).namelist())

    exported = c.get(f"{p}/items/{spec['key']}/export.docx?roundtrip=edit").content

    def upload(content, dry_run=True):
        return c.post(f"{p}/items/{spec['key']}/import-docx",
                      files={"file": ("review.docx", io.BytesIO(content), "application/x")},
                      data={"dry_run": str(dry_run).lower()})

    untouched = upload(exported)
    assert untouched["summary"]["updated"] == 0 and untouched["summary"]["unchanged"] == 2  # images, tables, links

    # The reviewer makes a word in r2 bold; r1 (with image and table) stays untouched.
    doc = Document(io.BytesIO(exported))
    for sdt in doc.element.body.iter(qn("w:sdt")):
        tag = sdt.find(f"{qn('w:sdtPr')}/{qn('w:tag')}").get(qn("w:val"))
        if tag.startswith(f"alm:{r2['id']}:") and tag.endswith(":desc"):
            run = next(sdt.iter(qn("w:r")))
            rpr = run.find(qn("w:rPr"))
            if rpr is None:
                rpr = run.makeelement(qn("w:rPr"), {})
                run.insert(0, rpr)
            rpr.append(rpr.makeelement(qn("w:b"), {}))
    buf = io.BytesIO()
    doc.save(buf)
    res = upload(buf.getvalue(), dry_run=False)
    assert res["summary"]["updated"] == 1, res
    assert c.get(f"{p}/items/{r2['key']}")["description"] == "<p><strong>Simple text.</strong></p>"
    assert c.get(f"{p}/items/{r1['key']}")["description"] == rt.canonical(rich)


def test_reqif_round_trip_with_images(team, project, admin):
    c = team["contributor"]
    p = f"/projects/{project}"
    spec = new_item(c, project, "specification", "Exchange spec")
    up = c.post(f"{p}/images", files={"file": ("dim.png", io.BytesIO(png((5, 5, 200))), "image/png")}, expect=201)
    rich = (f'<p>Mount with <strong>M20</strong> thread.</p><ol><li><p>clean</p></li><li><p>mount</p></li></ol>'
            f'<img src="{up["url"]}" alt="drawing">')
    new_item(c, project, "system_requirement", "Mechanical interface", parent=spec["key"], description=rich)
    plain = new_item(c, project, "specification", "No pictures")
    assert c.get(f"{p}/items/{plain['key']}/reqif").headers["content-type"].startswith("application/xml")

    pkg = c.get(f"{p}/items/{spec['key']}/reqif")
    assert pkg.headers["content-disposition"].endswith('.reqifz"')
    z = zipfile.ZipFile(io.BytesIO(pkg.content))
    names = z.namelist()
    assert any(n.endswith(".reqif") for n in names) and any(n.startswith("images/") for n in names)
    xml = z.read(next(n for n in names if n.endswith(".reqif"))).decode()
    assert "<xhtml:strong>M20</xhtml:strong>" in xml and "xhtml:object" in xml

    admin.post("/projects", {"key": "SUPP", "name": "Supplier", "template": "systems_engineering"})
    res = admin.post("/projects/SUPP/import-reqif",
                     files={"file": ("in.reqifz", io.BytesIO(pkg.content), "application/zip")},
                     data={"dry_run": "false"})
    assert res["applied"] is True and res["summary"]["created"] >= 2, res
    items = admin.get("/projects/SUPP/items?type=system_requirement")["items"]
    detail = admin.get(f"/projects/SUPP/items/{items[0]['key']}")
    assert detail["description"] == rt.canonical(rich)  # formatting and image identical
    # A user who only belongs to the supplier project can see the imported image.
    from conftest import login

    sam = admin.post("/users", {"username": "sam", "display_name": "Sam", "password": "password-123"})
    admin.put("/projects/SUPP/members", {"user_id": sam["id"], "role": "viewer"})
    login(admin.c.app, "sam", "password-123").get(up["url"].removeprefix("/api/v1"))


def test_spreadsheet_round_trip_keeps_formatting(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    rich = "<p>Use <strong>stainless</strong> steel.</p><ul><li><p>316L</p></li></ul>"
    item = new_item(c, project, "system_requirement", "Material", description=rich)
    csv_bytes = c.get(f"{p}/export.csv").content
    assert b"**stainless**" in csv_bytes
    res = c.post(f"{p}/import", files={"file": ("items.csv", io.BytesIO(csv_bytes), "text/csv")},
                 data={"dry_run": "false"})
    assert all(r["action"] in ("unchanged", "created") for r in res["results"]), res
    assert c.get(f"{p}/items/{item['key']}")["version"] == "A.1"
    edited = csv_bytes.decode("utf-8-sig").replace("**stainless**", "**stainless** or *titanium*")
    c.post(f"{p}/import", files={"file": ("items.csv", io.BytesIO(edited.encode()), "text/csv")},
           data={"dry_run": "false"})
    after = c.get(f"{p}/items/{item['key']}")
    assert after["version"] == "A.2" and "<em>titanium</em>" in after["description"] and "<li>" in after["description"]


def test_archive_carries_images(team, project, admin):
    c = team["contributor"]
    up = c.post(f"/projects/{project}/images", files={"file": ("a.png", io.BytesIO(png()), "image/png")}, expect=201)
    new_item(c, project, "system_requirement", "Pictured", description=f'<img src="{up["url"]}" alt="x">')
    archive = admin.get(f"/projects/{project}/archive")
    data = archive if isinstance(archive, dict) else json.loads(archive.content)
    assert data["format_version"] == 2 and data["images"][0]["sha256"] == up["sha256"]


def test_reqif_text_in_angle_brackets_survives_the_import():
    """A ReqIF value's own text is data, not markup. "Set <Signal_Name> to true" used to be spliced into the HTML
    string unescaped, re-parsed as a tag, and silently lost — a placeholder in angle brackets is ordinary wording in
    an engineering requirement, so the whole phrase disappeared."""
    import xml.etree.ElementTree as ET

    from almlight.core.richtext import canonical
    from almlight.modules.io.rich_render import xhtml_to_html

    def imported(inner: str) -> str:
        el = ET.fromstring(f'<the xmlns="http://www.w3.org/1999/xhtml">{inner}</the>')
        return canonical(xhtml_to_html(el))

    assert imported("Set &lt;Signal_Name&gt; to true") == "<p>Set &lt;Signal_Name&gt; to true</p>"
    assert imported("Pressure &lt; 2 bar at inlet") == "<p>Pressure &lt; 2 bar at inlet</p>"
    assert imported("x &lt;b&gt;bold&lt;/b&gt; y") == "<p>x &lt;b&gt;bold&lt;/b&gt; y</p>"
    assert imported("A &amp; B") == "<p>A &amp; B</p>"
    # markup that really is markup still renders: the escaping is of the value's own text only
    assert imported("<p>real <b>bold</b> here</p>") == "<p>real <strong>bold</strong> here</p>"


# --- Word and PDF export: bounded tables, nothing lost on the way through Word ---------------------------------------


def _docx(html: str):
    from almlight.modules.io.rich_render import html_to_docx

    doc = Document()
    html_to_docx(doc, doc, html)
    return doc


def _cell(content="x", **attrs):
    return rt.Block("cell", children=[rt.Block("p", inlines=[rt.Run(content)])], attrs=attrs)


def _table(rows):
    return rt.Block("table", children=[rt.Block("tr", children=list(r)) for r in rows])


def _pdf_styles():
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    base = getSampleStyleSheet()["BodyText"]
    return {k: ParagraphStyle(k, parent=base) for k in ("body", "cell", "meta", "code", "req")}


def test_row_and_column_spans_are_limited_to_what_the_word_writer_can_build():
    from almlight.modules.io import rich_render as rr

    # the sanitiser and the writer read the same two numbers
    assert rr.MAX_ROWSPAN == rt.MAX_ROWSPAN and rr.MAX_COLSPAN == rt.MAX_COLSPAN
    keep = f'<table><tbody><tr><td colspan="{rt.MAX_COLSPAN}" rowspan="{rt.MAX_ROWSPAN}"><p>x</p></td></tr></tbody></table>'
    assert f'rowspan="{rt.MAX_ROWSPAN}"' in rt.canonical(keep) and f'colspan="{rt.MAX_COLSPAN}"' in rt.canonical(keep)
    too_big = f'<table><tbody><tr><td rowspan="{rt.MAX_ROWSPAN + 1}"><p>x</p></td></tr></tbody></table>'
    assert "rowspan" not in rt.canonical(too_big)  # refused: the cell stays a single cell


def test_a_row_span_cannot_reach_pythons_recursion_limit_in_the_word_export():
    """python-docx merges a vertical span by recursing once per row. A 1000-row span (which the sanitiser used to
    accept) raised RecursionError and aborted the whole document export. Whatever a table model asks for, the writer
    must stay far below the interpreter's limit."""
    import inspect
    import sys

    from almlight.modules.io.rich_render import DocxWriter

    rows = [[_cell(rowspan=1000)]] + [[_cell()] for _ in range(1500)]
    doc = Document()
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(len(inspect.stack()) + 400)  # a span of 1000 needs about 1000 frames; the cap needs ~110
    try:
        DocxWriter(doc).write(doc, [_table(rows)])
    finally:
        sys.setrecursionlimit(limit)
    merged = doc.tables[0].rows[0].cells[0]._tc
    span = 1 + sum(1 for r in doc.tables[0]._tbl.tr_lst[1:] if r.tc_lst[0].vMerge is not None)
    assert merged.vMerge is not None and span == rt.MAX_ROWSPAN


def test_a_table_cannot_make_the_export_allocate_the_grid_its_attributes_ask_for(monkeypatch):
    """3.8 KB of HTML: 40 cells of 100 x 100 spans. It used to build a set of 400 000 positions and a grid of the same
    size per writer; a few more cells ran a 2.5 GB process out of memory."""
    from reportlab.platypus import Table

    from almlight.modules.io import rich_render as rr

    html = ("<table><tbody><tr>" + '<td colspan="100" rowspan="100"><p>x</p></td>' * 40 + "</tr>"
            + "<tr><td><p>y</p></td></tr>" * 99 + "</tbody></table>")
    placements, nrows, ncols, truncated = rr.table_layout(rt.parse_html(html)[0])
    assert nrows * ncols <= rr.MAX_TABLE_CELLS and not truncated
    assert all(rs == 1 and cs == 1 for _, _, rs, cs, _ in placements)  # too many span positions: spans dropped
    assert len(placements) == 40 + 99  # ... but every cell is still there

    # the same bound, at a size the writers can be run at: 5 cells of 10 x 10 are 500 positions, the budget is 400
    small = ("<table><tbody><tr>" + '<td colspan="10" rowspan="10"><p>x</p></td>' * 5 + "</tr>"
             + "<tr><td><p>y</p></td></tr>" * 9 + "</tbody></table>")
    monkeypatch.setattr(rr, "MAX_TABLE_CELLS", 400)
    doc = _docx(small)
    assert (len(doc.tables[0].rows), len(doc.tables[0].columns)) == (10, 5)
    assert not [c for r in doc.tables[0]._tbl.tr_lst for c in r.tc_lst if c.grid_span > 1 or c.vMerge is not None]
    flowables = rr.pdf_flowables(small, _pdf_styles(), max_width=400)
    assert isinstance(flowables[0], Table) and len(flowables) == 1
    assert not [cmd for cmd in flowables[0]._bkgrndcmds + flowables[0]._spanCmds]

    # ragged beyond any budget: the rows and columns that fit are kept, and the document says so
    ragged = ("<table><tbody><tr>" + "<td><p>a</p></td>" * 150 + "</tr>" + "<tr><td><p>b</p></td></tr>" * 500
              + "</tbody></table>")
    monkeypatch.setattr(rr, "MAX_TABLE_COLS", 20)
    placements, nrows, ncols, truncated = rr.table_layout(rt.parse_html(ragged)[0])
    assert truncated and ncols == 20 and nrows == 400 // 20 and len(placements) == 20 + (nrows - 1)
    doc = _docx(ragged)
    assert (len(doc.tables[0].rows), len(doc.tables[0].columns)) == (20, 20)
    assert rr.TABLE_TRUNCATED_NOTE in [p.text for p in doc.paragraphs]
    flowables = rr.pdf_flowables(ragged, _pdf_styles(), max_width=400)
    assert len(flowables) == 2 and rr.TABLE_TRUNCATED_NOTE in flowables[1].text


def test_a_table_within_the_limits_keeps_its_spans_and_a_row_span_stops_at_the_last_row():
    from almlight.modules.io import rich_render as rr

    html = ('<table><tbody><tr><th colspan="2"><p>H</p></th></tr><tr><td rowspan="2"><p>a</p></td><td><p>b</p></td></tr>'
            '<tr><td><p>c</p></td></tr></tbody></table>')
    placements, nrows, ncols, truncated = rr.table_layout(rt.parse_html(html)[0])
    assert (nrows, ncols, truncated) == (3, 2, False) and [(p[2], p[3]) for p in placements] == [(1, 2), (2, 1), (1, 1),
                                                                                                    (1, 1)]
    assert rr.docx_roundtrip_html(html) == rt.canonical(html)
    # in HTML a row span cannot reach past the last row; it used to add empty rows to the table instead
    short = '<table><tbody><tr><td rowspan="50"><p>a</p></td><td><p>b</p></td></tr></tbody></table>'
    assert len(_docx(short).tables[0].rows) == 1
    # a colspan reaching over a rowspan from above would overlap it: the later cell keeps one position
    overlap = ('<table><tbody><tr><td><p>a</p></td><td rowspan="2"><p>b</p></td></tr>'
               '<tr><td colspan="2"><p>c</p></td></tr></tbody></table>')
    placements, nrows, ncols, _ = rr.table_layout(rt.parse_html(overlap)[0])
    assert (nrows, ncols) == (2, 2) and [(p[2], p[3]) for p in placements] == [(1, 1), (2, 1), (1, 1)]
    table = _docx(overlap).tables[0]
    assert len(table.rows) == 2 and {c.text for r in table.rows for c in r.cells} == {"a", "b", "c"}


LIST_CONTAINING = [
    "- item\n\n  ```\n  code\n  ```",  # code block in a list item
    "- a\n\n  > q",  # quotation in a list item
    "- a\n\n  | h |\n  |---|\n  | c |",  # table in a list item
    "- a\n\n  ---",  # rule in a list item
    "1. one\n\n   ```\n   x\n   ```\n\n2. two",  # in a numbered list; the next item stays an item
    "- a\n  - b\n\n    ```\n    deep\n    ```\n\n  - c\n- d",  # code in a nested item, siblings after it
    "- a\n\n  para 2\n\n  ```\n  x\n  ```\n\n  para 3",  # code between two paragraphs of one item
]
QUOTES = [
    "> - a\n> - b",  # list in a quotation
    "> ```\n> code\n> ```",
    "> # head",
    "> | a |\n> |---|\n> | b |",
    "> para\n>\n> - a\n>\n> para 2",  # mixed
    "> outer\n>\n> > inner",  # nested quotations stay nested
    "> > only inner",
    "> text",  # plain quotations still work as before
    "- a\n\n  > - b",  # list in a quotation in a list item
]


@pytest.mark.parametrize("md", LIST_CONTAINING + QUOTES)
def test_blocks_inside_list_items_and_quotations_survive_word(md):
    """Word has no container for "this code belongs to that bullet"; they used to come back as siblings of the list,
    and a quotation holding a list came back as a plain list. The export and the reader must agree on both."""
    from almlight.modules.io.rich_render import docx_roundtrip_html

    html = rt.normalize_input(md)
    assert docx_roundtrip_html(html) == rt.canonical(html)


def test_a_list_item_that_starts_with_a_block_stays_one_item_after_word():
    from almlight.modules.io.rich_render import docx_roundtrip_html

    html = "<ul><li><pre><code>first</code></pre></li><li><p>b</p></li></ul>"
    assert docx_roundtrip_html(html) == html


def test_plain_lists_and_quotations_are_written_as_before():
    """Content controls are only for what Word cannot say with a paragraph style: plain text must not grow any."""
    doc = _docx(rt.normalize_input("> quote\n\n- a\n  - b\n\n1. x"))
    assert not list(doc.element.body.iter(qn("w:sdt")))
    names = [p.style.name for p in doc.paragraphs]
    assert names == ["ALM Quote", "List Bullet", "List Bullet 2", "List Number"]


@pytest.mark.parametrize("kind", ["ul", "ol"])
def test_lists_nest_as_deep_as_word_allows(kind):
    from almlight.modules.io.rich_render import MAX_LIST_LEVELS, docx_roundtrip_html

    def nested(depth, with_extras=False):
        extra = "<p>more</p><pre><code>c</code></pre>" if with_extras else ""
        inner = ""
        for n in range(depth, 0, -1):
            inner = f"<{kind}><li><p>level {n}</p>{extra if n == depth else ''}{inner}</li></{kind}>"
        return inner

    for depth in (3, 4, 6, MAX_LIST_LEVELS):
        html = rt.canonical(nested(depth))
        assert docx_roundtrip_html(html) == html, depth
    html = rt.canonical(nested(5, with_extras=True))  # a second paragraph and code in a level-5 item
    assert docx_roundtrip_html(html) == html
    # Word's own limit is nine levels: a tenth joins the ninth rather than breaking the file
    too_deep = rt.canonical(nested(MAX_LIST_LEVELS + 1))
    assert docx_roundtrip_html(too_deep) == rt.canonical(nested(MAX_LIST_LEVELS)).replace(
        f"level {MAX_LIST_LEVELS}</p>", f"level {MAX_LIST_LEVELS}</p></li><li><p>level {MAX_LIST_LEVELS + 1}</p>")
    # the deeper styles exist, indent further, and the first one's numbering is not shared with the shallower lists
    doc = _docx(rt.canonical(nested(6)))
    assert [p.style.name for p in doc.paragraphs] == [
        f"List {'Bullet' if kind == 'ul' else 'Number'}" + (f" {n}" if n > 1 else "") for n in range(1, 7)]


def test_code_keeps_its_indentation_and_tabs_through_word():
    from almlight.modules.io.rich_render import docx_roundtrip_html

    html = rt.canonical("<pre><code>def f(x):\n    if x:\n\treturn  1\n\n  # two  spaces</code></pre>")
    assert "    if x:" in html and "\treturn  1" in html
    assert docx_roundtrip_html(html) == html
    # ... while prose still collapses whitespace, and a tab in prose is a space
    p = _docx("<p>a  b</p>")
    assert docx_roundtrip_html("<p>a  b</p>") == "<p>a b</p>" and p.paragraphs[0].text == "a b"


@pytest.mark.parametrize("html", [
    '<p><a href="https://x.org">one<br>two</a> after</p>',  # a break inside a link does not split it
    '<p><a href="https://x.org"><span data-type="item-ref" data-key="SYS-1">SYS-1</span></a> t</p>',  # linked ref
    "<p><strong>a<br>b</strong> c</p>",  # a break inside bold stays bold
    '<p><em><span data-type="item-ref" data-key="SYS-2">SYS-2</span></em></p>',
    '<p><a href="https://x.org"><code><span data-type="item-ref" data-key="SYS-3">SYS-3</span></code></a></p>',
])
def test_marks_on_breaks_and_item_references_survive_word(html):
    from almlight.modules.io.rich_render import docx_roundtrip_html

    html = rt.canonical(html)
    assert docx_roundtrip_html(html) == html


def test_a_linked_item_reference_keeps_its_link_in_the_pdf():
    from almlight.modules.io.rich_render import _rl_inline

    blocks = rt.parse_html('<p><a href="https://x.org"><strong><span data-type="item-ref" data-key="SYS-1">SYS-1'
                           '</span></strong></a></p>')
    out = _rl_inline(blocks[0].inlines, "Courier")
    assert out.startswith('<a href="https://x.org"') and "<b>" in out and "SYS-1" in out
    # a break is still a break (and never wrapped, which ReportLab would not parse inside a link)
    br = rt.parse_html('<p><a href="https://x.org">a<br>b</a></p>')[0].inlines
    assert _rl_inline(br, "Courier").count("<br/>") == 1


def test_description_with_blocks_in_list_items_is_not_flattened_by_a_word_round_trip(team, project):
    """The data-loss path: the export flattened a code block out of its list item; if the reviewer then changed
    anything in that text, the flattened text was written back as the whole description."""
    c = team["contributor"]
    p = f"/projects/{project}"
    spec = new_item(c, project, "specification", "Spec")
    rich = ("<ul><li><p>first</p><pre><code>if x:\n    go()</code></pre></li><li><p>second</p></li></ul>"
            "<blockquote><ul><li><p>quoted</p></li></ul></blockquote><p>tail</p>")
    req = new_item(c, project, "system_requirement", "Req", parent=spec["key"], description=rich)
    exported = c.get(f"{p}/items/{spec['key']}/export.docx?roundtrip=edit").content

    def upload(content, dry_run):
        return c.post(f"{p}/items/{spec['key']}/import-docx",
                      files={"file": ("review.docx", io.BytesIO(content), "application/x")},
                      data={"dry_run": str(dry_run).lower()})

    assert upload(exported, True)["summary"]["updated"] == 0
    doc = Document(io.BytesIO(exported))
    for sdt in doc.element.body.iter(qn("w:sdt")):
        tag = sdt.find(f"{qn('w:sdtPr')}/{qn('w:tag')}").get(qn("w:val"))
        if tag.startswith(f"alm:{req['id']}:") and tag.endswith(":desc"):
            run = next(sdt.iter(qn("w:r")))  # "first"
            rpr = run.find(qn("w:rPr"))
            if rpr is None:
                rpr = run.makeelement(qn("w:rPr"), {})
                run.insert(0, rpr)
            rpr.append(rpr.makeelement(qn("w:b"), {}))
    buf = io.BytesIO()
    doc.save(buf)
    assert upload(buf.getvalue(), False)["summary"]["updated"] == 1
    assert c.get(f"{p}/items/{req['key']}")["description"] == rt.canonical(rich).replace(
        "<p>first</p>", "<p><strong>first</strong></p>", 1)


def test_a_template_that_cannot_give_deeper_list_levels_keeps_level_three():
    """Customer templates bring their own list styles; one whose level-3 style has no numbering cannot be copied. The
    export must not fail on a deeply nested list, it falls back to what it did before."""
    from almlight.modules.io.rich_render import DocxWriter

    doc = Document()
    ppr = doc.styles["List Bullet 3"].element.pPr
    ppr.remove(ppr.numPr)
    html = "".join(f"<ul><li><p>{n}</p>" for n in range(1, 6)) + "</li></ul>" * 5
    DocxWriter(doc).write(doc, rt.parse_html(html))
    assert [p.style.name for p in doc.paragraphs] == ["List Bullet", "List Bullet 2", "List Bullet 3", "List Bullet 3",
                                                      "List Bullet 3"]
    assert "List Bullet 4" not in {s.name for s in doc.styles}
