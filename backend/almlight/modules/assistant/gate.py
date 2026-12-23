"""How many language-model calls run at the same time.

A question to a model takes seconds to minutes and holds a worker thread of the server for all of that time. Without a
limit a few people (or one script) could occupy every worker and leave nothing for the rest of the application. So the
process allows ``ALMLIGHT_MODEL_CALLS_MAX`` runs at once (default 3), of which one person may have
``ALMLIGHT_MODEL_CALLS_PER_USER`` (default 1); the next one is refused with 429 and a ``Retry-After`` header instead of
waiting. 0 switches a limit off. The count lives in the process — Ariadne runs as exactly one replica.

A *run* is what one request does with the model: the questions of a derivation preview, or one turn of the assistant
(which may call the model several times between its tools).
"""

from __future__ import annotations

import threading
import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

from almlight.core.config import get_settings
from almlight.core.errors import TooManyRequests

BUSY = "The language model is busy with other requests — try again in a moment"
BUSY_YOU = "You already have a request waiting for the language model — wait for it to finish"
RETRY_AFTER = "10"

_lock = threading.Lock()
_running = 0
_per_user: Counter[uuid.UUID] = Counter()


def _refusal(user_id: uuid.UUID) -> str | None:
    """Why one more run is not allowed now (call with the lock held)."""
    s = get_settings()
    if s.model_calls_per_user > 0 and _per_user[user_id] >= s.model_calls_per_user:
        return BUSY_YOU
    if s.model_calls_max > 0 and _running >= s.model_calls_max:
        return BUSY
    return None


def check(user_id: uuid.UUID) -> None:
    """Raise 429 when a run would be refused right now (an early answer before a streamed response starts)."""
    with _lock:
        reason = _refusal(user_id)
    if reason:
        raise TooManyRequests(reason, headers={"Retry-After": RETRY_AFTER})


@contextmanager
def slot(user_id: uuid.UUID) -> Iterator[None]:
    """Hold one run for the person while the body runs; raises 429 (and runs nothing) when the limits are reached."""
    global _running
    with _lock:
        reason = _refusal(user_id)
        if reason is None:
            _running += 1
            _per_user[user_id] += 1
    if reason:
        raise TooManyRequests(reason, headers={"Retry-After": RETRY_AFTER})
    try:
        yield
    finally:
        with _lock:
            _running -= 1
            _per_user[user_id] -= 1
            if _per_user[user_id] <= 0:
                del _per_user[user_id]


def running() -> int:
    """Runs in progress (tests, diagnostics)."""
    with _lock:
        return _running
