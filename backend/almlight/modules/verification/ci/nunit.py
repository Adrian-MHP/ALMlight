"""NUnit result XML: version 3 (``<test-run>``) and 2.6 (``<test-results>``).

NUnit 3: classname ``@classname``, name ``@methodname``; ``@fullname`` and ``@name`` (parameters included) are further
ids. NUnit 2.6: ``@name`` is the full name; it is split at the last dot before any parameter list.
"""
from __future__ import annotations

from typing import Any

from almlight.modules.verification.ci.model import ParsedCase, ParsedReport, clean, message_of, no_cases, to_ms
from almlight.modules.verification.ci.xmlsafe import load_root

FORMAT = "nunit"
LABEL = "NUnit XML"


def _message(case: Any, *paths: str) -> str | None:
    for path in paths:
        text = message_of(case.findtext(path) or "")
        if text:
            return text
    return None


def _v3_case(case: Any) -> ParsedCase:
    outcome, label = (case.get("result") or "").strip(), (case.get("label") or "").strip()
    message: str | None = None
    if outcome == "Passed":
        result = "passed"
    elif outcome == "Failed":
        result = "blocked" if label in ("Invalid", "Cancelled") else "failed"
        message = _message(case, "failure/message", "reason/message", "assertions/assertion/message")
    elif outcome == "Skipped":  # label Ignored or Explicit: the test did not run
        result = "skipped"
        message = _message(case, "reason/message")
    elif outcome == "Warning":
        result = "passed"
        message = _message(case, "reason/message", "assertions/assertion/message", "failure/message")
    else:  # Inconclusive and anything new
        result = "not_run"
        message = _message(case, "reason/message")
    name = clean(case.get("methodname")) or clean(case.get("name"))
    full, short = clean(case.get("fullname")), clean(case.get("name"))
    return ParsedCase(clean(case.get("classname")), name, result, to_ms(case.get("duration")), message,
                      hints=tuple(x for x in (short, full) if x), ids=tuple(x for x in (full, short) if x))


def _split_name(full: str) -> tuple[str, str]:
    """``Ns.Class.Method(1.5)`` -> (``Ns.Class``, ``Method(1.5)``): the dots inside the argument list do not count."""
    head, paren, args = full.partition("(")
    classname, _, method = head.rpartition(".")
    return classname, method + paren + args


_V2 = {"Success": "passed", "Failure": "failed", "Error": "failed", "NotRunnable": "blocked", "Cancelled": "blocked",
       "Inconclusive": "not_run", "Ignored": "skipped", "Skipped": "skipped"}


def _v2_case(case: Any) -> ParsedCase:
    outcome = (case.get("result") or "").strip()
    result = _V2.get(outcome, "not_run")
    if result in ("passed", "failed") and (case.get("executed") or "").strip().lower() == "false":
        result = "skipped"
    message = _message(case, "failure/message", "reason/message") if result != "passed" else None
    full = clean(case.get("name"))
    classname, name = _split_name(full)
    return ParsedCase(classname, name, result, to_ms(case.get("time")), message, hints=(full,) if full else ())


def _properties(suite: Any) -> dict[str, str]:
    found: dict[str, str] = {}
    if suite is not None:
        for prop in suite.findall("properties/property"):
            name, value = clean(prop.get("name")), clean(prop.get("value"))
            if name in ("build", "environment") and value:
                found[name] = value
    return found


def parse_nunit(content: bytes) -> ParsedReport:
    root = load_root(content, FORMAT, LABEL, ("test-run", "test-results"))
    v3 = root.tag == "test-run"
    cases = [(_v3_case if v3 else _v2_case)(c) for c in root.iter("test-case")]
    if not cases:
        raise no_cases(LABEL)
    return ParsedReport("nunit3" if v3 else "nunit2", cases, _properties(root.find("test-suite")) if v3 else {})
