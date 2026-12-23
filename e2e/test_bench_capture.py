"""Bench capture in the browser: add lines to a BOM with quantity in one step each (Enter keeps the cursor for the next
one), a "+" on a tree node, and several photos attached to one item at once and shown as a gallery with a lightbox.
Written, not run by the author: the browser gate runs it against a fresh demo database."""

import struct
import uuid
import zlib

from playwright.sync_api import Page, expect

from conftest import choose, login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """A solid-colour PNG, built by hand so the test needs no imaging library."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def make(page: Page, title: str, level: str = "product") -> str:
    resp = page.request.post(f"{API}/items", data={"type": "system_element", "title": title, "fields": {"level": level}})
    assert resp.ok, resp.text()
    return resp.json()["key"]


def test_quick_add_two_lines_to_a_bom(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    product = make(page, f"Bench product {tag}")
    page.goto(f"/p/DEMO/structure?root={product}&view=bom")
    expect(page.get_by_test_id("bom-quick-add")).to_be_visible()
    title = page.get_by_test_id("quick-title")

    page.get_by_test_id("quick-type").click()
    page.get_by_role("option", name="System Element", exact=True).first.click()
    title.fill(f"Water pump {tag}")
    page.get_by_test_id("quick-qty").fill("2")
    page.get_by_test_id("quick-find").fill("10")
    title.press("Enter")
    expect(page.get_by_test_id("bom-table")).to_contain_text(f"Water pump {tag}")
    expect(title).to_be_focused()           # the cursor is ready for the next line
    expect(title).to_have_value("")

    title.fill(f"Heater {tag}")
    page.get_by_test_id("quick-qty").fill("1")
    title.press("Enter")
    expect(page.get_by_test_id("bom-table")).to_contain_text(f"Heater {tag}")

    rows = page.request.get(f"{API}/items/{product}/bom").json()["rows"]
    assert [(r["title"], r["quantity"], r["find_number"]) for r in rows] == [
        (f"Water pump {tag}", 2, "10"), (f"Heater {tag}", 1, None)]
    shot(page, "bench-quick-add")


def test_plus_on_a_tree_node_adds_an_item_with_its_line(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    product = make(page, f"Tree product {tag}")
    page.goto(f"/p/DEMO/structure?root={product}")
    page.get_by_test_id(f"tree-add-{product}").click()
    choose(page, "item-type", "System Element")
    page.get_by_test_id("item-title").fill(f"Housing {tag}")
    expect(page.get_by_test_id("item-line-attributes")).to_be_visible()
    page.get_by_test_id("field-quantity").fill("4")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("tree-add-" + product)).to_be_visible()
    rows = page.request.get(f"{API}/items/{product}/bom").json()["rows"]
    assert [(r["title"], r["quantity"]) for r in rows] == [(f"Housing {tag}", 4)]


def test_two_photos_in_one_step_show_as_a_gallery(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    item = make(page, f"Photographed part {tag}", level="component")
    page.goto(f"/p/DEMO/items/{item}?tab=files")
    with page.expect_file_chooser() as chooser:
        page.get_by_test_id("upload-photos").click()
    chooser.value.set_files([
        {"name": "front.png", "mimeType": "image/png", "buffer": png(60, 40, (200, 40, 40))},
        {"name": "back.png", "mimeType": "image/png", "buffer": png(60, 40, (40, 40, 200))},
    ])
    thumbs = page.get_by_test_id("gallery-thumb")
    expect(thumbs).to_have_count(2)
    for img in thumbs.locator("img").all():
        page.wait_for_function("el => el.complete && el.naturalWidth > 0", arg=img.element_handle())
    detail = page.request.get(f"{API}/items/{item}").json()
    assert detail["version"] == "A.2" and len(detail["attachments"]) == 2  # one new iteration for both photos

    thumbs.first.click()
    preview = page.get_by_test_id("file-preview")
    expect(preview).to_be_visible()
    page.wait_for_function("el => el.complete && el.naturalWidth > 0", arg=preview.element_handle())
    first = preview.get_attribute("src")
    page.get_by_test_id("lightbox-next").click()
    expect(preview).not_to_have_attribute("src", first or "")
    shot(page, "bench-gallery")
