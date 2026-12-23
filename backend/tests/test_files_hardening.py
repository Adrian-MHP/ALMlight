"""Files and thumbnails under hostile or unlucky input: a hash from stored metadata or an uploaded archive never becomes
part of a path, decoding is bounded, a refused batch leaves nothing in the content store, and a file that says it is
an image is one - in the single upload as in the batch."""

from __future__ import annotations

import io
import json
import threading
import time

import pytest
from PIL import Image
from sqlalchemy import select

from almlight.core.config import get_settings
from almlight.modules.items import storage, thumbnails
from almlight.modules.items.models import Item, ItemVersion
from tests.test_bench_capture import batch, bomb_png, element, jpeg, png

SHA = "0123456789abcdef" * 4


def stored_files() -> set[str]:
    root = get_settings().files_dir
    return {str(p) for p in root.rglob("*") if p.is_file()} if root.exists() else set()


def attach(c, project, item, name="plate.jpg", data=None, ctype="image/jpeg"):
    data = data if data is not None else jpeg(60, 30, (12, 200, 34))
    return c.post(f"/projects/{project}/items/{item['key']}/attachments",
                  files={"file": (name, io.BytesIO(data), ctype)}, expect=201)["attachments"][-1]


# --- the hash is never a path --------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["/etc/passwd", "../../etc/passwd", "../" * 5, "", "A" * 64, SHA[:-1], SHA + "0",
                                   "g" * 64, SHA.upper(), "ab/cd/" + "e" * 52])
def test_a_value_that_is_not_a_sha256_is_never_a_path(value):
    assert not storage.valid_sha256(value)
    assert not storage.exists(value)
    with pytest.raises(Exception) as err:
        storage.blob_path(value)
    assert getattr(err.value, "status_code", None) == 404
    with pytest.raises(Exception) as err:
        thumbnails.cache_path(value, 256)
    assert getattr(err.value, "status_code", None) == 404
    assert storage.valid_sha256(SHA)


@pytest.mark.parametrize("bad", ["/etc/passwd", "../../../../etc/passwd", "ABCDEF" + "0" * 58])
def test_a_stored_row_with_a_bad_hash_gives_404_for_download_and_thumbnail(team, project, db, bad):
    c = team["contributor"]
    item = element(c, project)
    att = attach(c, project, item)
    url = f"/projects/{project}/items/{item['key']}/attachments/{att['id']}"
    c.get(url, expect=200)
    db.rollback()
    row = db.execute(select(Item).where(Item.key == item["key"])).scalar_one()
    head = db.get(ItemVersion, row.head_version_id)
    row.attachments = [{**a, "sha256": bad} for a in row.attachments]
    head.attachments = [{**a, "sha256": bad} for a in head.attachments]
    db.commit()
    for suffix in ("", "?inline=true", "/thumbnail", "/thumbnail?size=128"):
        res = c.get(url + suffix, expect=404)
        assert res["error"]["code"] == "not_found"
    c.get(f"{url}/thumbnail?version={row.version_no}", expect=404)


def archive_with_attachment(team, project, admin):
    c = team["contributor"]
    item = element(c, project)
    att = attach(c, project, item)
    archive = admin.get(f"/projects/{project}/archive")
    assert archive["blobs"] == [att["sha256"]]
    return item, att, archive


def import_archive(admin, data, key, expect):
    raw = json.dumps(data).encode()
    return admin.post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(raw), "application/json")},
                      data={"key": key}, expect=expect)


def set_attachment_hash(archive, value):
    for raw in archive["items"]:
        for v in raw["versions"]:
            for a in v["attachments"]:
                a["sha256"] = value
    return archive


def test_an_archive_with_an_unchecked_hash_is_refused_and_creates_nothing(team, project, admin):
    item, att, archive = archive_with_attachment(team, project, admin)
    for n, value in enumerate(["/etc/passwd", "../../../../etc/passwd", "../..", att["sha256"].upper(), "", None, 5]):
        crafted = set_attachment_hash(json.loads(json.dumps(archive)), value)
        err = import_archive(admin, crafted, f"BAD{n}", 422)
        assert err["error"]["code"] == "validation_failed" and "attachment" in err["error"]["message"]
        admin.get(f"/projects/BAD{n}", expect=404)  # nothing was created


def test_an_archive_hash_that_is_valid_but_not_among_its_blobs_is_refused(team, project, admin):
    item, att, archive = archive_with_attachment(team, project, admin)
    other = set_attachment_hash(json.loads(json.dumps(archive)), SHA)  # well formed, but the blobs list names another
    assert "not listed" in import_archive(admin, other, "NOTLISTED", 422)["error"]["message"]
    admin.get("/projects/NOTLISTED", expect=404)
    silent = json.loads(json.dumps(archive))
    silent["blobs"] = []
    import_archive(admin, silent, "NOBLOBS", 422)


def test_an_archive_with_a_bad_blob_list_is_refused(team, project, admin):
    item, att, archive = archive_with_attachment(team, project, admin)
    for blobs in (["/etc/passwd"], [att["sha256"], "../x"], "not a list", [7]):
        crafted = json.loads(json.dumps(archive))
        crafted["blobs"] = blobs
        assert "not a SHA-256" in import_archive(admin, crafted, "BADBLOBS", 422)["error"]["message"]
    admin.get("/projects/BADBLOBS", expect=404)


def test_an_honest_archive_still_imports_and_the_file_downloads(team, project, admin):
    item, att, archive = archive_with_attachment(team, project, admin)
    assert import_archive(admin, archive, "GOODCOPY", (200, 201))["key"] == "GOODCOPY"
    copied = admin.get(f"/projects/GOODCOPY/items/{item['key']}")["attachments"][0]
    res = admin.get(f"/projects/GOODCOPY/items/{item['key']}/attachments/{copied['id']}")
    assert res.status_code == 200 and res.content[:2] == b"\xff\xd8"


def test_only_an_admin_imports_an_archive(team, project, admin):
    item, att, archive = archive_with_attachment(team, project, admin)
    raw = json.dumps(archive).encode()
    team["contributor"].post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(raw), "application/json")},
                             data={"key": "NOPE"}, expect=403)


# --- thumbnails: bounded decoding ----------------------------------------------------------------------------------


def exif_png(width, height, orientation):
    exif = Image.Exif()
    exif[0x0112] = orientation
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 120, 200)).save(buf, "PNG", exif=exif)
    return buf.getvalue()


@pytest.mark.parametrize("orientation, upright_is_landscape", [(1, True), (2, True), (3, True), (4, True),
                                                               (5, False), (6, False), (7, False), (8, False)])
def test_orientation_is_applied_to_the_small_image_for_every_format(team, project, orientation, upright_is_landscape):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    for name, data, ctype in (("p.png", exif_png(200, 100, orientation), "image/png"),
                              ("p.jpg", jpeg(200, 100, orientation=orientation), "image/jpeg")):
        att = attach(c, project, item, name, data, ctype)
        thumb = Image.open(io.BytesIO(c.get(f"{url}/attachments/{att['id']}/thumbnail?size=128").content))
        assert thumb.size == ((128, 64) if upright_is_landscape else (64, 128))


def test_orientation_moves_the_pixels_not_just_the_size(team, project):
    """Rotate 90 degrees clockwise to show upright (tag 6): the stored top left corner ends up at the top right."""
    c = team["contributor"]
    item = element(c, project)
    src = Image.new("RGB", (40, 20), (255, 255, 255))
    src.paste((255, 0, 0), (0, 0, 10, 10))  # a red block at the top left
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    src.save(buf, "PNG", exif=exif)
    att = attach(c, project, item, "o.png", buf.getvalue(), "image/png")
    res = c.get(f"/projects/{project}/items/{item['key']}/attachments/{att['id']}/thumbnail?size=128")
    thumb = Image.open(io.BytesIO(res.content))
    assert thumb.size == (20, 40)
    red = thumb.getpixel((15, 5))
    assert red[0] > 200 and red[1] < 60 and thumb.getpixel((2, 35))[1] > 200


def test_a_large_png_is_served_up_to_the_cap_and_refused_above(team, project, monkeypatch):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    att = attach(c, project, item, "wide.png", png(400, 300), "image/png")
    assert c.get(f"{url}/attachments/{att['id']}/thumbnail?size=512").status_code == 200
    other = attach(c, project, item, "wide2.png", png(401, 300), "image/png")
    monkeypatch.setattr(thumbnails, "MAX_PIXELS_OTHER", 120_000)  # 401 x 300 = 120,300 pixels: one over
    err = c.get(f"{url}/attachments/{other['id']}/thumbnail", expect=413)
    assert err["error"]["code"] == "too_large" and "too many pixels" in err["error"]["message"]
    assert not thumbnails.cache_path(other["sha256"], 256).exists()
    # a JPEG of the same size is only held to the (higher) JPEG cap
    jpg = attach(c, project, item, "wide.jpg", jpeg(401, 300), "image/jpeg")
    assert c.get(f"{url}/attachments/{jpg['id']}/thumbnail").status_code == 200
    monkeypatch.setattr(thumbnails, "MAX_PIXELS", 120_000)
    jpg2 = attach(c, project, item, "wide2.jpg", jpeg(401, 300, (1, 2, 3)), "image/jpeg")
    c.get(f"{url}/attachments/{jpg2['id']}/thumbnail", expect=413)


def test_the_real_caps_hold(team, project):
    assert thumbnails.MAX_PIXELS == 64_000_000 and thumbnails.MAX_PIXELS_OTHER == 32_000_000
    c = team["contributor"]
    item = element(c, project)
    plain = attach(c, project, item, "huge.bin", bomb_png(6000, 6000), "application/octet-stream")  # 36 MP PNG header
    err = c.get(f"/projects/{project}/items/{item['key']}/attachments/{plain['id']}/thumbnail", expect=413)
    assert "36 megapixels, at most 32" in err["error"]["message"]


def test_formats_outside_the_four_are_not_decoded(team, project):
    c = team["contributor"]
    item = element(c, project)
    bmp, tiff = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (8, 8)).save(bmp, "BMP")
    Image.new("RGB", (8, 8)).save(tiff, "TIFF")
    for name, data in (("a.bmp", bmp.getvalue()), ("a.tif", tiff.getvalue())):
        att = attach(c, project, item, name, data, "application/octet-stream")
        res = c.get(f"/projects/{project}/items/{item['key']}/attachments/{att['id']}/thumbnail", expect=415)
        assert res["error"]["code"] == "unsupported_media_type"


def test_at_most_two_images_are_decoded_at_the_same_time(team, project, monkeypatch):
    shas = []
    for n in range(6):
        data = jpeg(30, 30, (n * 30, 9, 9))
        shas.append(storage.store(io.BytesIO(data))[0])
    running, peak, lock = 0, 0, threading.Lock()

    def slow_decode(source, size):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.15)
        with lock:
            running -= 1
        return Image.new("RGB", (4, 4))

    monkeypatch.setattr(thumbnails, "_decode", slow_decode)
    monkeypatch.setattr(thumbnails, "WAIT_SECONDS", 30)
    done = []
    threads = [threading.Thread(target=lambda s=s: done.append(thumbnails.thumbnail(s, 128))) for s in shas]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(done) == 6 and peak == 2


def test_a_third_request_waits_then_gets_503_and_a_cached_one_is_served(team, project, monkeypatch):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}"
    cached = attach(c, project, item, "a.jpg", jpeg(50, 50, (9, 9, 200)))
    fresh = attach(c, project, item, "b.jpg", jpeg(50, 50, (200, 9, 9)))
    assert c.get(f"{url}/attachments/{cached['id']}/thumbnail").status_code == 200
    full = threading.BoundedSemaphore(2)
    full.acquire()
    full.acquire()  # two decodes are running
    monkeypatch.setattr(thumbnails, "_SLOTS", full)
    monkeypatch.setattr(thumbnails, "WAIT_SECONDS", 0.2)
    started = time.monotonic()
    res = c.get(f"{url}/attachments/{fresh['id']}/thumbnail", expect=503)
    assert 0.2 <= time.monotonic() - started < 5
    assert res["error"]["code"] == "busy"
    raw = c.c.get(f"/api/v1{url}/attachments/{fresh['id']}/thumbnail")
    assert raw.status_code == 503 and raw.headers["retry-after"] == "5"
    assert not thumbnails.cache_path(fresh["sha256"], 256).exists()
    assert c.get(f"{url}/attachments/{cached['id']}/thumbnail").status_code == 200  # a cache hit needs no slot
    full.release()
    full.release()
    assert c.get(f"{url}/attachments/{fresh['id']}/thumbnail").status_code == 200  # and it works again


def test_a_slot_is_given_back_when_decoding_fails(team, project):
    c = team["contributor"]
    item = element(c, project)
    bad = attach(c, project, item, "x.bin", b"BM" + b"\x00" * 30, "application/octet-stream")
    for _ in range(5):  # more failures than slots
        c.get(f"/projects/{project}/items/{item['key']}/attachments/{bad['id']}/thumbnail", expect=415)
    good = attach(c, project, item)
    assert c.get(f"/projects/{project}/items/{item['key']}/attachments/{good['id']}/thumbnail").status_code == 200


def test_thumbnails_are_not_stored_by_the_browser(team, project):
    c = team["contributor"]
    item = element(c, project)
    att = attach(c, project, item)
    raw = c.c.get(f"/api/v1/projects/{project}/items/{item['key']}/attachments/{att['id']}/thumbnail")
    assert raw.status_code == 200 and raw.headers["cache-control"] == "no-store"
    again = c.c.get(f"/api/v1/projects/{project}/items/{item['key']}/attachments/{att['id']}/thumbnail",
                    headers={"If-None-Match": raw.headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == "no-store"


# --- a refused batch leaves nothing behind -------------------------------------------------------------------------


def test_a_batch_with_an_empty_file_stores_nothing(team, project):
    c = team["contributor"]
    item = element(c, project)
    before = stored_files()
    files = batch(("one.jpg", jpeg(33, 31, (1, 2, 3)), "image/jpeg"), ("empty.txt", b"", "text/plain"),
                  ("two.jpg", jpeg(34, 31, (3, 2, 1)), "image/jpeg"))
    err = c.post(f"/projects/{project}/items/{item['key']}/attachments", files=files, expect=422)
    assert "empty" in err["error"]["message"] and err["error"]["details"]["file"] == "empty.txt"
    assert stored_files() == before
    assert c.get(f"/projects/{project}/items/{item['key']}")["attachments"] == []


def test_a_batch_with_a_fake_image_stores_nothing(team, project):
    c = team["contributor"]
    item = element(c, project)
    before = stored_files()
    files = batch(("one.jpg", jpeg(35, 31, (1, 2, 3)), "image/jpeg"), ("fake.png", b"<svg onload=alert(1)>", "image/png"))
    err = c.post(f"/projects/{project}/items/{item['key']}/attachments", files=files, expect=422)
    assert "not a readable one" in err["error"]["message"] and err["error"]["details"]["file"] == "fake.png"
    assert stored_files() == before


def test_a_batch_over_the_total_or_a_single_file_over_its_limit_stores_nothing(team, project, monkeypatch):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}/attachments"
    settings = get_settings()
    before = stored_files()
    first, second = b"a" * 700_000, b"b" * 700_000
    monkeypatch.setattr(settings, "max_batch_upload_mb", 1)
    err = c.post(url, files=batch(("a.bin", first, "application/octet-stream"),
                                  ("b.bin", second, "application/octet-stream")), expect=422)
    assert "together exceed" in err["error"]["message"] and stored_files() == before
    monkeypatch.setattr(settings, "max_batch_upload_mb", 200)
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    err = c.post(url, files=batch(("small.bin", b"x" * 10, "application/octet-stream"),
                                  ("big.bin", b"c" * (1024 * 1024 + 1), "application/octet-stream")), expect=422)
    assert "upload limit" in err["error"]["message"] and err["error"]["details"]["file"] == "big.bin"
    assert stored_files() == before


def test_a_batch_of_good_files_is_still_stored_and_readable_afterwards(team, project):
    c = team["contributor"]
    item = element(c, project)
    files = batch(("a.jpg", jpeg(36, 31), "image/jpeg"), ("b.png", png(12, 12), "image/png"),
                  ("c.txt", b"notes", "text/plain"), ("d.gif", b"GIF89a but nothing else", "image/gif"))
    err = c.post(f"/projects/{project}/items/{item['key']}/attachments", files=files, expect=422)
    assert err["error"]["details"]["file"] == "d.gif"  # the last file is no GIF: nothing is stored
    ok = batch(("a.jpg", jpeg(36, 31), "image/jpeg"), ("b.png", png(12, 12), "image/png"),
               ("c.txt", b"notes", "text/plain"))
    out = c.post(f"/projects/{project}/items/{item['key']}/attachments", files=ok, expect=201)["attachments"]
    assert [a["filename"] for a in out] == ["a.jpg", "b.png", "c.txt"]
    for a in out:
        assert c.get(f"/projects/{project}/items/{item['key']}/attachments/{a['id']}").status_code == 200


# --- the single upload has the same image check as the batch -------------------------------------------------------


@pytest.mark.parametrize("ctype", ["image/png", "image/jpeg", "image/gif", "image/webp", "IMAGE/PNG; charset=x"])
def test_a_single_file_that_claims_to_be_an_image_must_be_one(team, project, ctype):
    c = team["contributor"]
    item = element(c, project)
    before = stored_files()
    err = c.post(f"/projects/{project}/items/{item['key']}/attachments",
                 files={"file": ("photo", io.BytesIO(b"<svg onload=alert(1)>"), ctype)}, expect=422)
    assert "not a readable one" in err["error"]["message"]
    assert stored_files() == before and c.get(f"/projects/{project}/items/{item['key']}")["attachments"] == []
    wrong = c.post(f"/projects/{project}/items/{item['key']}/attachments",
                   files={"file": ("photo.png", io.BytesIO(jpeg()), "image/png")}, expect=422)  # a JPEG called a PNG
    assert wrong["error"]["details"]["file"] == "photo.png"


def test_a_single_file_that_is_what_it_says_or_says_nothing_is_stored(team, project):
    c = team["contributor"]
    item = element(c, project)
    url = f"/projects/{project}/items/{item['key']}/attachments"
    webp = io.BytesIO()
    Image.new("RGB", (9, 9)).save(webp, "WEBP")
    for name, data, ctype in (("a.png", png(), "image/png"), ("b.jpg", jpeg(), "image/jpeg"),
                              ("c.webp", webp.getvalue(), "image/webp"), ("d.txt", b"hello", "text/plain"),
                              ("e.svg", b"<svg/>", "image/svg+xml"), ("f.bin", b"\x00\x01", "application/octet-stream")):
        res = c.post(url, files={"file": (name, io.BytesIO(data), ctype)}, expect=201)
        stored = res["attachments"][-1]
        assert stored["filename"] == name and stored["size"] == len(data)
        assert c.get(f"{url}/{stored['id']}").content == data  # the stream was rewound: the whole file is stored


def test_the_batch_limit_raises_the_ceiling_of_the_request_body(monkeypatch):
    from almlight.core.bodylimit import BodyLimitMiddleware
    from almlight.main import create_app

    settings = get_settings()

    def ceiling():
        app = create_app()
        return next(m.kwargs["max_bytes"] for m in app.user_middleware if m.cls is BodyLimitMiddleware)

    assert ceiling() == (max(settings.max_upload_mb, settings.max_batch_upload_mb, 200) + 1) * 1024 * 1024
    monkeypatch.setattr(settings, "max_batch_upload_mb", 500)
    assert ceiling() == 501 * 1024 * 1024
