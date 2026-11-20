"""A global cap on the size of a request body.

Uploads are spooled to disk by the multipart parser *before* a handler checks its own limit (20 / 50 / 100 MB), so a
client could make the server spool any amount of data. This pure ASGI middleware refuses a body above the cap with
413: at once when ``Content-Length`` already says so, and by counting the bytes on the receive stream for a chunked
body (no ``Content-Length``) or a client that lies about it. The per-endpoint limits stay as they are; this one is the
ceiling above all of them.

An exception raised inside ``receive()`` would be swallowed by the framework's body parsing (a 400 "error parsing the
body"), so the middleware answers itself: it sends the 413 when the count passes the cap, tells the application that
the client has gone (``http.disconnect``) and drops whatever the application tries to send afterwards.
"""

from __future__ import annotations

import json
from typing import Any

from almlight.core import i18n

MESSAGE = "The request body is too large"
INVALID_LENGTH = "The Content-Length header is not a number"


class BodyLimitMiddleware:
    def __init__(self, app: Any, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        declared = headers.get(b"content-length", b"").strip()
        if declared:
            if not declared.isdigit():  # not a number: no request this server can read the end of
                await self._refuse(headers, send, status=400, code="invalid_content_length",
                                   message=INVALID_LENGTH)
                return
            # more digits than any size we accept: too large without turning the digits into an integer (Python
            # refuses to convert a number of thousands of digits)
            digits = declared.lstrip(b"0") or b"0"
            if len(digits) > 19 or int(digits) > self.max_bytes:
                await self._refuse(headers, send)
                return
        received = 0
        started = False  # the application has begun its own response
        refused = False  # we have answered 413: the application's messages are dropped from now on

        async def limited_receive() -> Any:
            nonlocal received, refused
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes and not started:
                    refused = True
                    await self._refuse(headers, send)
                    return {"type": "http.disconnect"}
            return message

        async def limited_send(message: Any) -> None:
            nonlocal started
            if refused:
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, limited_send)
        except Exception:
            if not refused:
                raise
            # the client has been answered (413) and told that the connection is gone: whatever the application raises
            # about that (a body that ended early) is not a server fault

    async def _refuse(self, headers: dict[bytes, bytes], send: Any, *, status: int = 413,
                      code: str = "payload_too_large", message: str = MESSAGE) -> None:
        locale = i18n.parse_accept_language(headers.get(b"accept-language", b"").decode("latin-1"))
        body = json.dumps({"error": {"code": code, "message": i18n.tr(message, locale) or message,
                                     "details": {"reason": code, "max_bytes": self.max_bytes}}}).encode()
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
            (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})
