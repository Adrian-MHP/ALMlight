"""Bench capture: a line created together with its item (quantity, unit, find number ...), several files attached in
one step (one iteration, one suspect pass, one audit entry, all or nothing) and thumbnails of attached images
(derived, cached by hash, no metadata, orientation applied, never a replacement of the original)."""

from __future__ import annotations

import hashlib
import io
import struct
import zlib

from PIL import Image
from sqlalchemy import func, select

from almlight.core.config import get_settings
from almlight.modules.items import thumbnails
from almlight.modules.items.models import Item
from almlight.modules.items.service import MAX_FILES_PER_UPLOAD
from tests.conftest import new_item

DE = {"Accept-Language": "de-DE,de;q=0.9,en;q=0.8"}


def jpeg(width=40, height=20, color=(200, 30, 30), orientation=None, make=None) -> bytes:
    """A JPEG, optionally with EXIF (camera orientation, make, GPS) like a phone photo."""
    im = Image.new("RGB", (width, height), color)
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if make:
        exif[0x010F] = make
        exif.get_ifd(0x8825)[1] = "N"  # a GPS tag
    buf = io.BytesIO()
    if orientation or make:
        im.save(buf, "JPEG", exif=exif)
    else:
        im.save(buf, "JPEG")
    return buf.getvalue()


def png(width=10, height=10, mode="RGB", color=(10, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, (width, height), color).save(buf, "PNG")
    return buf.getvalue()


def bomb_png(width=70000, height=70000) -> bytes:
    """A PNG whose header claims far more pixels than anyone would send: nothing but a header and a stub of data."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00")) + chunk(b"IEND", b""))


def batch(*files: tuple[str, bytes, str]):
    return [("files", (name, io.BytesIO(data), ctype)) for name, data, ctype in files]


def photos(n=5):
    return batch(*[(f"IMG_{i}.jpg", jpeg(color=(i * 40, 50, 90)), "image/jpeg") for i in range(n)])


def element(c, project, title="Coffee machine", **extra):
    return new_item(c, project, "system_element", title, fields={"level": "product"}, **extra)


def counts(db):
    db.rollback()
    return db.execute(select(func.count()).select_from(Item)).scalar_one()


def audit(c, project, action):
    return c.get(f"/projects/{project}/audit?action={action}")


# --- a line created together with its item ----------------------------------------------------------------------


def test_create_below_a_parent_with_the_line_attributes(team, project):
    c = team["contributor"]
    root = element(c, project)
    child = c.post(f"/projects/{project}/items", {
        "type": "system_element", "title": "Water pump", "fields": {"level": "component"}, "parent": root["key"],
        "parent_attributes": {"quantity": 3, "unit": "pcs", "find_number": "20", "effective_from": "2026-01-01"},
    }, expect=201)
    rows = c.get(f"/projects/{project}/items/{root['key']}/bom")["rows"]
    assert [(r["key"], r["quantity"], r["unit"], r["find_number"], r["effective_from"]) for r in rows] == \
        [(child["key"], 3, "pcs", "20", "2026-01-01")]
    tree = c.get(f"/projects/{project}/items/{root['key']}/tree")
    assert tree["children"][0]["link"]["attributes"]["quantity"] == 3
    # a second line goes behind the first, the way "add line" works in a structure editor
    c.post(f"/projects/{project}/items", {"type": "system_element", "title": "Heater", "fields": {"level": "component"},
                                          "parent": root["key"], "parent_attributes": {"quantity": 1}}, expect=201)
    assert [r["title"] for r in c.get(f"/projects/{project}/items/{root['key']}/bom")["rows"]] == ["Water pump", "Heater"]


def test_the_line_belongs_to_the_chosen_view(team, project):
    c = team["contributor"]
    asm = new_item(c, project, "manufacturing_assembly", "Manufacturing", fields={"level": "product"})
    made = c.post(f"/projects/{project}/items", {
        "type": "system_element", "title": "Gasket", "fields": {"level": "component"}, "parent": asm["key"],
        "view": "manufacturing", "parent_attributes": {"quantity": 4}}, expect=201)
    rows = c.get(f"/projects/{project}/items/{asm['key']}/bom?view=manufacturing")["rows"]
    assert [(r["key"], r["quantity"], r["link_type"]) for r in rows] == [(made["key"], 4, "assembled_from")]
    # the link type may also be named; one outside the view is refused
    c.post(f"/projects/{project}/items", {
        "type": "system_element", "title": "Seal", "fields": {"level": "component"}, "parent": asm["key"],
        "view": "manufacturing", "parent_link": "assembled_from", "parent_attributes": {"quantity": 1}}, expect=201)
    refused = c.post(f"/projects/{project}/items", {
        "type": "system_element", "title": "Nope", "fields": {"level": "component"}, "parent": asm["key"],
        "view": "manufacturing", "parent_link": "contains"}, expect=422)
    assert "not a link type of the view" in refused["error"]["message"]


def test_invalid_line_attributes_refuse_and_create_no_item(team, project, db):
    c = team["contributor"]
    root = element(c, project)
    before = counts(db)
    base = {"type": "system_element", "title": "Pump", "fields": {"level": "component"}, "parent": root["key"]}
    for attrs, field in (({"quantity": -2}, "quantity"), ({"quantity": "many"}, "quantity"),
                         ({"unit": "furlongs"}, "unit"), ({"colour": "red"}, "colour"),
                         ({"effective_from": "not-a-date"}, "effective_from")):
        err = c.post(f"/projects/{project}/items", {**base, "parent_attributes": attrs}, expect=422)
        assert field in err["error"]["details"]["fields"], err
    assert counts(db) == before  # no item, no key burned in the list
    assert c.get(f"/projects/{project}/items/{root['key']}/bom")["rows"] == []
    # attributes without a parent and a link type that does not allow the pair are refused as well
    c.post(f"/projects/{project}/items", {"type": "system_element", "title": "Loose", "fields": {"level": "component"},
                                          "parent_attributes": {"quantity": 1}}, expect=422)
    c.post(f"/projects/{project}/items", {**base, "parent_link": "satisfies"}, expect=422)
    c.post(f"/projects/{project}/items", {**base, "parent_link": "no_such_type"}, expect=422)
    assert counts(db) == before


def test_creating_a_line_needs_the_contributor_role_and_a_parent_of_the_project(team, project, admin):
    c, v = team["contributor"], team["viewer"]
    root = element(c, project)
    body = {"type": "system_element", "title": "Pump", "fields": {"level": "component"}, "parent": root["key"],
            "parent_attributes": {"quantity": 1}}
    v.post(f"/projects/{project}/items", body, expect=403)
    admin.post("/projects", {"key": "OT", "name": "Other", "template": "systems_engineering"})
    other = element(admin, "OT", "Other product")
    c.post(f"/projects/{project}/items", {**body, "parent": other["id"]}, expect=404)  # looked up in this project only
    c.post(f"/projects/{project}/items", {**body, "parent": "ZZ-99"}, expect=404)


# --- several files in one step ----------------------------------------------------------------------------------


def test_five_photos_make_one_iteration_one_suspect_pass_and_one_audit_entry(team, project):
    c = team["contributor"]
    stake = new_item(c, project, "stakeholder_requirement", "Brew a cup in a minute")
    req = new_item(c, project, "system_requirement", "Heat water")
    c.post(f"/projects/{project}/links", {"type": "derives_from", "source": req["key"], "target": stake["key"]})
    url = f"/projects/{project}/items/{stake['key']}"
    assert stake["version"] == "A.1"
    out = c.post(f"{url}/attachments", files=photos(5), expect=201)
    assert out["version"] == "A.2" and out["iteration"] == 2  # one iteration for five files
    assert [a["filename"] for a in out["attachments"]] == [f"IMG_{i}.jpg" for i in range(5)]
    assert len({a["id"] for a in out["attachments"]}) == 5
    assert [v["version"] for v in c.get(f"{url}/versions")] == ["A.2", "A.1"]
    assert len(c.get(f"{url}/versions/2")["attachments"]) == 5
    entries = audit(c, project, "item.attachment_added")
    assert len(entries) == 1  # one entry that names every file
    assert all(f"IMG_{i}.jpg" in entries[0]["summary"] for i in range(5)) and "5 files" in entries[0]["summary"]
    assert entries[0]["details"]["count"] == 5 and len(entries[0]["details"]["attachments"]) == 5
    assert entries[0]["details"]["suspect_links"] == 1  # one suspect pass, reason names the one new version
    link = c.get(f"/projects/{project}/items/{req['key']}/links")[0]
    assert link["suspect"] is True and "A.2" in link["suspect_reason"]
    for a in out["attachments"]:  # every file is there, byte for byte
        assert hashlib.sha256(c.get(f"{url}/attachments/{a['id']}").content).hexdigest() == a["sha256"]


def test_the_bracket_name_and_mixed_use_work_and_the_single_file_api_is_unchanged(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}/attachments"
    one = c.post(url, files={"file": ("notes.txt", io.BytesIO(b"hello"), "text/plain")}, expect=201)
    assert one["version"] == "A.2" and [a["filename"] for a in one["attachments"]] == ["notes.txt"]
    two = c.post(url, files=[("files[]", ("a.jpg", io.BytesIO(jpeg()), "image/jpeg")),
                            ("files[]", ("b.png", io.BytesIO(png()), "image/png"))], expect=201)
    assert two["version"] == "A.3" and len(two["attachments"]) == 3
    # an empty file is a legal single upload as ever
    assert c.post(url, files={"file": ("empty.bin", io.BytesIO(b""), "application/octet-stream")},
                  expect=201)["version"] == "A.4"
    single = audit(c, project, "item.attachment_added")
    assert [e["details"].get("attachment", {}).get("filename") for e in single if "attachment" in e["details"]] \
        == ["empty.bin", "notes.txt"]


def test_one_invalid_file_attaches_nothing(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    fine = c.post(f"{url}/attachments", files=photos(1), expect=201)
    for bad, message in ((("empty.jpg", b"", "image/jpeg"), "is empty"),
                         (("fake.jpg", b"this is not a picture", "image/jpeg"), "not a readable one"),
                         (("wrong.png", jpeg(), "image/png"), "not a readable one")):
        err = c.post(f"{url}/attachments", files=batch(("ok1.jpg", jpeg(), "image/jpeg"), bad,
                                                       ("ok2.jpg", jpeg(), "image/jpeg")), expect=422)
        assert message in err["error"]["message"] and err["error"]["details"]["file"] == bad[0]
    after = c.get(url)
    assert after["version"] == fine["version"] and [a["id"] for a in after["attachments"]] == \
        [a["id"] for a in fine["attachments"]]
    assert len(audit(c, project, "item.attachment_added")) == 1


def test_size_limits_per_file_and_in_total_refuse_everything(team, project, monkeypatch):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    settings = get_settings()
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    err = c.post(f"{url}/attachments", files=batch(("a.bin", b"x" * 100, "application/octet-stream"),
                                                   ("big.bin", b"y" * (1024 * 1024 + 1), "application/octet-stream")),
                 expect=422)
    assert "upload limit" in err["error"]["message"] and err["error"]["details"]["file"] == "big.bin"
    monkeypatch.setattr(settings, "max_upload_mb", 100)
    monkeypatch.setattr(settings, "max_batch_upload_mb", 1)
    half = b"z" * (600 * 1024)
    err = c.post(f"{url}/attachments", files=batch(("p1.bin", half + b"1", "application/octet-stream"),
                                                   ("p2.bin", half + b"2", "application/octet-stream")), expect=422)
    assert "together exceed" in err["error"]["message"]
    after = c.get(url)
    assert after["version"] == "A.1" and after["attachments"] == []


def test_more_than_twenty_files_are_refused(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    files = batch(*[(f"f{i}.txt", f"file {i}".encode(), "text/plain") for i in range(MAX_FILES_PER_UPLOAD + 1)])
    err = c.post(f"{url}/attachments", files=files, expect=422)
    assert "At most 20 files" in err["error"]["message"]
    assert c.get(url)["attachments"] == []
    exactly = batch(*[(f"f{i}.txt", f"file {i}".encode(), "text/plain") for i in range(MAX_FILES_PER_UPLOAD)])
    assert len(c.post(f"{url}/attachments", files=exactly, expect=201)["attachments"]) == 20
    c.post(f"{url}/attachments", expect=422)  # no file at all


def test_frozen_items_and_other_roles_and_other_projects_refuse_a_batch(team, project, make_user):
    c, v = team["contributor"], team["viewer"]
    req = new_item(c, project, "system_requirement", "Seal against splashes")
    url = f"/projects/{project}/items/{req['key']}/attachments"
    v.post(url, files=photos(2), expect=403)
    outsider, _ = make_user()
    outsider.post(url, files=photos(2), expect=404)
    assert c.post(f"/projects/{project}/items/{req['key']}/transitions/submit", {})["status"] == "done"
    locked = c.post(url, files=photos(2), expect=423)
    assert locked["error"]["code"] == "locked"
    assert c.get(f"/projects/{project}/items/{req['key']}")["attachments"] == []


def test_a_file_checked_out_by_someone_else_stays_untouched_by_a_batch(team, project):
    """New files never touch an existing one: the batch is accepted, the other user's check-out stays, and replacing
    or removing that file is still blocked."""
    c, m = team["contributor"], team["manager"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    first = c.post(f"{url}/attachments", files=batch(("part.step", b"ISO-10303-21;", "application/step")))
    held = first["attachments"][0]
    c.post(f"{url}/attachments/{held['id']}/checkout", {})
    out = m.post(f"{url}/attachments", files=photos(3), expect=201)
    mine = next(a for a in out["attachments"] if a["id"] == held["id"])
    assert mine["checked_out_by"]["username"] == "carla" and mine["sha256"] == held["sha256"] and mine["revision"] == 1
    assert len(out["attachments"]) == 4
    m.delete(f"{url}/attachments/{held['id']}", expect=409)
    m.post(f"{url}/attachments/{held['id']}/revisions", files={"file": ("part.step", io.BytesIO(b"other"), "x/y")},
           expect=409)


# --- thumbnails -------------------------------------------------------------------------------------------------


def test_a_thumbnail_is_derived_cached_by_hash_and_leaves_the_original_alone(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    original = jpeg(800, 600, make="TestCam", orientation=1)
    att = c.post(f"{url}/attachments", files=batch(("bench.jpg", original, "image/jpeg")))["attachments"][0]
    sha = att["sha256"]
    assert sha == hashlib.sha256(original).hexdigest()
    path = thumbnails.cache_path(sha, 256)
    assert not path.exists()
    res = c.get(f"{url}/attachments/{att['id']}/thumbnail?size=256")
    assert res.headers["content-type"] == "image/jpeg" and res.headers["cache-control"] == "no-store"
    assert res.headers["x-content-type-options"] == "nosniff" and "sandbox" in res.headers["content-security-policy"]
    thumb = Image.open(io.BytesIO(res.content))
    assert thumb.format == "JPEG" and max(thumb.size) == 256 and thumb.size == (256, 192)
    assert path.exists() and sha in path.name and "256" in path.parts  # content-addressed: hash and size
    made = path.stat().st_mtime_ns
    again = c.get(f"{url}/attachments/{att['id']}/thumbnail")  # 256 is the default
    assert again.content == res.content and path.stat().st_mtime_ns == made  # served from the cache
    other = c.get(f"{url}/attachments/{att['id']}/thumbnail?size=128")
    assert max(Image.open(io.BytesIO(other.content)).size) == 128
    assert thumbnails.cache_path(sha, 128).exists() and thumbnails.cache_path(sha, 128) != path
    # the original: same bytes, same hash, still carrying its metadata
    kept = c.get(f"{url}/attachments/{att['id']}").content
    assert kept == original and hashlib.sha256(kept).hexdigest() == sha
    assert Image.open(io.BytesIO(kept)).getexif().get(0x010F) == "TestCam"
    assert c.get(url)["attachments"][0]["sha256"] == sha
    # the browser may ask again cheaply
    etag = res.headers["etag"]
    assert c.get(f"{url}/attachments/{att['id']}/thumbnail", headers={"If-None-Match": etag}, expect=304).content == b""


def test_a_thumbnail_carries_no_metadata_and_applies_the_orientation(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    # stored as 40 x 20 with "rotate 90 degrees" in the EXIF data: it shows upright as 20 x 40
    original = jpeg(40, 20, orientation=6, make="TestCam")
    assert Image.open(io.BytesIO(original)).getexif().get(0x010F) == "TestCam"
    att = c.post(f"{url}/attachments", files=batch(("phone.jpg", original, "image/jpeg")))["attachments"][0]
    res = c.get(f"{url}/attachments/{att['id']}/thumbnail?size=128")
    thumb = Image.open(io.BytesIO(res.content))
    assert thumb.size == (20, 40)
    assert dict(thumb.getexif()) == {} and b"TestCam" not in res.content and b"Exif" not in res.content
    assert "icc_profile" not in thumb.info


def test_png_with_transparency_and_a_gif_have_thumbnails(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    gif = io.BytesIO()
    Image.new("P", (30, 30)).save(gif, "GIF")
    out = c.post(f"{url}/attachments", files=batch(("logo.png", png(300, 100, "RGBA", (0, 0, 0, 0)), "image/png"),
                                                   ("anim.gif", gif.getvalue(), "image/gif")))
    for a in out["attachments"]:
        res = c.get(f"{url}/attachments/{a['id']}/thumbnail")
        assert Image.open(io.BytesIO(res.content)).format == "JPEG"
    logo = Image.open(io.BytesIO(c.get(f"{url}/attachments/{out['attachments'][0]['id']}/thumbnail").content))
    assert logo.size == (256, 85) and logo.getpixel((5, 5))[0] > 240  # transparent areas are white, not black


def test_thumbnails_refuse_what_is_not_a_raster_image(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
    out = c.post(f"{url}/attachments", files=batch(
        ("notes.txt", b"just text", "text/plain"), ("logo.svg", svg, "image/svg+xml"),
        ("sheet.pdf", b"%PDF-1.4 test", "application/pdf"), ("camera.heic", b"\x00\x00\x00\x18ftypheic", "image/heic"),
        ("disguised.jpg", b"<svg onload=alert(1)>", "application/octet-stream")))["attachments"]
    for a in out:
        res = c.get(f"{url}/attachments/{a['id']}/thumbnail", expect=415)
        assert res["error"]["code"] == "unsupported_media_type"
    # an SVG is never shown inline, not even on request
    svg_att = next(a for a in out if a["filename"] == "logo.svg")
    forced = c.get(f"{url}/attachments/{svg_att['id']}?inline=true")
    assert forced.headers["content-disposition"].startswith("attachment")
    assert not thumbnails.cache_path(svg_att["sha256"], 256).exists()


def test_thumbnails_refuse_oversized_images_and_bombs(team, project, monkeypatch):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    big = c.post(f"{url}/attachments", files=batch(("big.png", png(40, 30), "image/png")))["attachments"][0]
    monkeypatch.setattr(thumbnails, "MAX_PIXELS_OTHER", 1000)  # 40 x 30 = 1200 pixels is now "too large"
    err = c.get(f"{url}/attachments/{big['id']}/thumbnail", expect=413)
    assert err["error"]["code"] == "too_large" and "too many pixels" in err["error"]["message"]
    assert not thumbnails.cache_path(big["sha256"], 256).exists()
    monkeypatch.undo()
    # a header that claims 4.9 billion pixels: the reader stops at the header, nothing is decoded or allocated; as an
    # upload that claims to be a PNG it is not a readable image, as a plain file it is stored and then refused
    assert "not a readable one" in c.post(f"{url}/attachments", files=batch(("bomb.png", bomb_png(), "image/png")),
                                          expect=422)["error"]["message"]
    bomb = c.post(f"{url}/attachments", files=batch(("bomb.bin", bomb_png(), "application/octet-stream")))
    bomb_att = next(a for a in bomb["attachments"] if a["filename"] == "bomb.bin")
    c.get(f"{url}/attachments/{bomb_att['id']}/thumbnail", expect=413)
    # between the limit of the server and Pillow's own limit the image is refused by the count, too
    mid = bomb_png(9000, 9000)  # 81 megapixels
    plain = c.post(f"{url}/attachments", files=batch(("mid.bin", mid, "application/octet-stream")))
    mid_att = next(a for a in plain["attachments"] if a["filename"] == "mid.bin")
    c.get(f"{url}/attachments/{mid_att['id']}/thumbnail", expect=413)


def test_thumbnail_rules_size_scope_and_roles(team, project, make_user, admin):
    c, v = team["contributor"], team["viewer"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    att = c.post(f"{url}/attachments", files=photos(1))["attachments"][0]
    for bad in ("0", "100", "1024", "-1", "abc"):
        c.get(f"{url}/attachments/{att['id']}/thumbnail?size={bad}", expect=422)
    assert v.get(f"{url}/attachments/{att['id']}/thumbnail").status_code == 200  # a reader sees the gallery
    outsider, _ = make_user()
    outsider.get(f"{url}/attachments/{att['id']}/thumbnail", expect=404)
    team["contributor"].get(f"{url}/attachments/{'0' * 8}-0000-0000-0000-{'0' * 12}/thumbnail", expect=404)
    # a project's attachment id does not open in another project
    admin.post("/projects", {"key": "OT", "name": "Other", "template": "systems_engineering"})
    mine = element(admin, "OT", "Other product")
    admin.get(f"/projects/OT/items/{mine['key']}/attachments/{att['id']}/thumbnail", expect=404)
    c.get(f"/projects/NOPE/items/{item['key']}/attachments/{att['id']}/thumbnail", expect=404)


def test_thumbnail_of_an_old_version_and_of_a_replaced_file(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    att = c.post(f"{url}/attachments", files=batch(("a.jpg", jpeg(80, 40, (255, 0, 0)), "image/jpeg")))["attachments"][0]
    v_old = c.get(url)["version_no"]
    c.post(f"{url}/attachments/{att['id']}/checkout", {})
    c.post(f"{url}/attachments/{att['id']}/revisions", files={"file": ("a.jpg", io.BytesIO(jpeg(80, 40, (0, 0, 255))),
                                                                       "image/jpeg")})
    new = Image.open(io.BytesIO(c.get(f"{url}/attachments/{att['id']}/thumbnail").content)).getpixel((5, 5))
    old = Image.open(io.BytesIO(c.get(f"{url}/attachments/{att['id']}/thumbnail?version={v_old}").content)).getpixel((5, 5))
    assert new[2] > 200 > new[0] and old[0] > 200 > old[2]  # each revision has its own thumbnail


# --- German ----------------------------------------------------------------------------------------------------


def test_german_messages_and_audit_summary(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    c.post(f"{url}/attachments", files=photos(2), expect=201)
    summary = c.get(f"/projects/{project}/items/{item['key']}/history", headers=DE)[0]["summary"]
    assert "2 Dateien an" in summary and "IMG_0.jpg, IMG_1.jpg" in summary
    err = c.post(f"{url}/attachments", files=batch(*[(f"f{i}", b"x", "text/plain") for i in range(21)]), headers=DE,
                 expect=422)
    assert err["error"]["message"] == "Höchstens 20 Dateien je Upload"
    res = c.get(f"{url}/attachments/{c.get(url)['attachments'][0]['id']}/thumbnail?size=99", headers=DE, expect=422)
    assert res["error"]["message"].startswith("Die Größe der Vorschau")
