"""Last round before the release: the generic demo closes its known passwords too, CSV exports are never cut (run and
BOM), inbound hooks stop reading at their limit, and a malformed Content-Length cannot crash the body cap."""

import asyncio
import csv
import io
import json

import pytest
from conftest import login, new_item
from openpyxl import load_workbook
from sqlalchemy import select

from almlight.core.bodylimit import BodyLimitMiddleware
from almlight.core.errors import NotFound
from almlight.modules.audit.models import AuditEntry
from almlight.modules.identity.models import User
from almlight.modules.integrations import router as hooks
from almlight.modules.io import xlsx_safe
from almlight.modules.verification import export

DEMO_USERNAMES = ("alex", "rita", "max")


@pytest.fixture
def settings_env(monkeypatch):
    """Change ALMLIGHT_* variables for one test; the cached settings are rebuilt now and again after the undo."""
    from almlight.core.config import get_settings

    def change(**env):
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        get_settings.cache_clear()

    yield change
    monkeypatch.undo()
    get_settings.cache_clear()


# --- 1: the generic demo closes its known passwords -------------------------------------------------------------------


def test_switching_demo_sign_in_off_replaces_the_known_demo_passwords_once(db, anon, app, settings_env):
    from almlight.seed.demo import seed_demo

    seed_demo(db)  # sign-in on: the known password
    assert all(login(app, name, "demo1234") for name in DEMO_USERNAMES)

    def hashes():
        db.expire_all()
        return {n: db.execute(select(User.password_hash).where(User.username == n)).scalar()
                for n in DEMO_USERNAMES}

    def changes():
        return db.execute(select(AuditEntry).where(AuditEntry.action == "user.password_changed")).scalars().all()

    known, before = hashes(), len(changes())
    seed_demo(db)  # another start with sign-in on changes nothing
    assert hashes() == known and len(changes()) == before
    settings_env(ALMLIGHT_DEMO_SIGN_IN="false")
    seed_demo(db)  # the project exists: the early return must not skip the rotation
    first = hashes()
    assert len(changes()) == before + len(DEMO_USERNAMES)
    assert all(e.details["reason"].startswith("demo sign-in switched off") for e in changes()[before:])
    for name in DEMO_USERNAMES:
        assert first[name] != known[name]
        anon.post("/auth/login", {"username": name, "password": "demo1234"}, expect=(400, 401, 403))
    seed_demo(db)  # a further start rotates nothing again
    assert hashes() == first and len(changes()) == before + len(DEMO_USERNAMES)


def test_a_real_account_of_a_demo_name_with_its_own_password_is_left_alone(db, app, settings_env):
    """Negative: only a password that is still the known demo one is replaced; the generic demo adopts accounts."""
    from almlight.modules.identity.service import create_user
    from almlight.seed.demo import seed_demo

    create_user(db, None, username="alex", display_name="A real colleague", password="a-private-password-1")
    seed_demo(db)  # adopts the account: its password stays the colleague's own
    settings_env(ALMLIGHT_DEMO_SIGN_IN="false")
    seed_demo(db)
    assert login(app, "alex", "a-private-password-1")


# --- 2: CSV is never cut ------------------------------------------------------------------------------------------------


def test_run_csv_keeps_a_long_text_and_run_xlsx_cuts_it():
    long = "word " * 8000  # 40 000 characters
    rows = [{"test_case": "TC-1", "comment": long, "result": "passed"}]
    csv_rows = export._table(rows, export.RECORD_COLUMNS, csv_text=True)
    comment = csv_rows[0][export.RECORD_COLUMNS.index("comment")]
    assert comment == long  # the whole text, a CSV has no cell limit
    xlsx_rows = export._table(rows, export.RECORD_COLUMNS)
    cut = xlsx_rows[0][export.RECORD_COLUMNS.index("comment")]
    assert len(cut) == xlsx_safe.MAX_CELL and cut.endswith("[cut]")  # an Excel cell is cut, visibly
    model = {"records": rows}
    text = export.export_csv(model).decode("utf-8-sig")
    assert long in text and "[cut]" not in text
    parsed = list(csv.reader(io.StringIO(text)))
    assert parsed[1][export.RECORD_COLUMNS.index("comment")] == long  # and it reads back whole
    formulas = export._table([{"comment": "=1+1"}], export.RECORD_COLUMNS, csv_text=True)
    assert formulas[0][export.RECORD_COLUMNS.index("comment")] == "'=1+1"  # still formula safe


def test_bom_csv_is_not_cut_and_bom_xlsx_is_(team, project, monkeypatch):
    from almlight.modules.bom import router as bom

    c = team["contributor"]
    top = new_item(c, project, "system_element", "Top", fields={"level": "product"})
    long = "part " * 8000
    monkeypatch.setattr(bom, "bom_rows", lambda *a, **k: [{"level": 1, "key": "SYS-9", "title": long,
                                                            "quantity": 2}])
    csv_text = c.c.get(f"/api/v1/projects/{project}/items/{top['key']}/bom.csv").content.decode("utf-8-sig")
    assert long in csv_text and "[cut]" not in csv_text
    xlsx = c.c.get(f"/api/v1/projects/{project}/items/{top['key']}/bom.xlsx").content
    title = [r for r in load_workbook(io.BytesIO(xlsx)).active.iter_rows(min_row=2, values_only=True)][0][3]
    assert len(title) == xlsx_safe.MAX_CELL and title.endswith("[cut]")


# --- 3: inbound hooks stop reading at their limit ------------------------------------------------------------------------


def request_with(headers, chunks):
    """A Starlette request over a scripted receive(); ``calls`` counts how many body messages were read."""
    from starlette.requests import Request

    calls = []
    queue = list(chunks)

    async def receive():
        calls.append(1)
        if not queue:
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.request", "body": queue.pop(0), "more_body": bool(queue)}

    scope = {"type": "http", "method": "POST", "path": "/", "headers": [(k.encode(), v.encode()) for k, v in headers]}
    return Request(scope, receive), calls


def test_a_hook_with_a_declared_length_over_the_limit_is_refused_before_reading():
    request, calls = request_with([("content-length", str(hooks.MAX_HOOK_BODY + 1))], [b"x"])
    with pytest.raises(NotFound, match="Payload too large"):
        asyncio.run(hooks._body(request))
    assert calls == []  # nothing was read
    request, calls = request_with([("content-length", "9" * 5000)], [b"x"])  # absurd: no integer conversion either
    with pytest.raises(NotFound):
        asyncio.run(hooks._body(request))
    assert calls == []


def test_a_chunked_hook_body_stops_at_the_limit_and_a_small_body_is_read(monkeypatch):
    monkeypatch.setattr(hooks, "MAX_HOOK_BODY", 1000)
    request, calls = request_with([], [b"y" * 400] * 50)  # no Content-Length, 20 000 bytes on offer
    with pytest.raises(NotFound, match="Payload too large"):
        asyncio.run(hooks._body(request))
    assert len(calls) <= 4  # stopped as soon as the count passed the limit
    request, _ = request_with([("content-length", "3")], [b"abc"])
    assert asyncio.run(hooks._body(request)) == b"abc"
    request, _ = request_with([("content-length", "banana")], [b"abc"])  # a nonsense header does not matter here
    assert asyncio.run(hooks._body(request)) == b"abc"


def test_the_real_hook_endpoint_answers_an_oversized_body_as_too_large(team, project, anon, monkeypatch):
    monkeypatch.setattr(hooks, "MAX_HOOK_BODY", 1000)
    res = anon.post(f"/hooks/github/{project}", content=b"z" * 2000, expect=404)
    assert res["error"]["message"] == "Payload too large"
    res = anon.post(f"/hooks/github/{project}", content=b"{}", expect=404)
    assert res["error"]["message"] == "Integration not configured"  # a small body gets as far as the lookup


# --- 4: a malformed Content-Length cannot crash the body cap -------------------------------------------------------------


def run_middleware(content_length, accept_language=b"en"):
    called, sent = [], []

    async def inner(scope, receive, send):
        called.append(1)

    async def send(message):
        sent.append(message)

    async def receive():
        raise AssertionError("the body must not be read")

    scope = {"type": "http", "headers": [(b"content-length", content_length), (b"accept-language", accept_language)]}
    asyncio.run(BodyLimitMiddleware(inner, 1000)(scope, receive, send))
    return called, sent


@pytest.mark.parametrize("value", [b"banana", b"12abc", b"-5", b"1.5", b"0x10", b"1 000"])
def test_a_content_length_that_is_not_a_number_is_a_400(value):
    called, sent = run_middleware(value)
    assert not called and sent[0]["status"] == 400
    body = json.loads(sent[1]["body"])
    assert body["error"]["code"] == "invalid_content_length"


def test_a_content_length_of_thousands_of_digits_is_a_413_without_converting_it():
    for value in (b"9" * 20, b"9" * 5000, b"0" * 5000 + b"5" * 20):
        called, sent = run_middleware(value)
        assert not called and sent[0]["status"] == 413
    called, sent = run_middleware(b"1000")  # exactly the cap: the application is called
    assert called and not sent
    called, sent = run_middleware(b"00000000000000000007")  # twenty digits, but the number is 7: fine
    assert called and not sent
    called, sent = run_middleware(b"abc", accept_language=b"de")
    assert json.loads(sent[1]["body"])["error"]["message"] == "Der Content-Length-Header ist keine Zahl"
