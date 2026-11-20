"""Visual Studio test results (``.trx``, the VSTest logger and ``dotnet test --logger trx``).

``Results/UnitTestResult`` is joined to ``TestDefinitions/UnitTest/TestMethod`` through ``testId``: classname = the
``className`` up to the first comma (the assembly part follows), name = the method's ``name`` (else the result's
``testName``). The namespace is ignored.
"""
from __future__ import annotations

import re

from almlight.modules.verification.ci.model import ParsedCase, ParsedReport, clean, message_of, no_cases, to_ms
from almlight.modules.verification.ci.xmlsafe import load_root, strip_namespaces

FORMAT = "trx"
LABEL = "VSTest TRX"
_OUTCOME = {
    "passed": "passed", "passedbutrunaborted": "passed", "completed": "passed",
    "failed": "failed", "error": "failed", "timeout": "failed",
    "aborted": "blocked", "disconnected": "blocked", "notrunnable": "blocked",
    "notexecuted": "skipped",
    "inconclusive": "not_run", "pending": "not_run", "inprogress": "not_run", "warning": "not_run",
}
_DURATION = re.compile(r"^(?:(\d{1,9})\.)?(\d{1,9}):(\d{1,2}):(\d{1,2}(?:\.\d{1,9})?)$")


def _duration_ms(text: str | None) -> int | None:
    """``hh:mm:ss.fffffff`` (optionally ``d.hh:mm:ss``) in milliseconds; anything unreadable or out of range is an
    unknown duration (never an error: the groups are bounded, so no integer can overflow a float)."""
    m = _DURATION.match((text or "").strip())
    if not m:
        return None
    days, hours, minutes, seconds = m.groups()
    try:
        return to_ms((int(days or 0) * 24 + int(hours)) * 3600 + int(minutes) * 60 + float(seconds))
    except (ValueError, OverflowError):
        return None


def parse_trx(content: bytes) -> ParsedReport:
    root = strip_namespaces(load_root(content, FORMAT, LABEL, ("TestRun",)))
    methods: dict[str, tuple[str, str]] = {}
    for unit in root.iter("UnitTest"):
        method = unit.find("TestMethod")
        if unit.get("id") and method is not None:
            methods[unit.get("id").lower()] = (clean((method.get("className") or "").split(",", 1)[0]),
                                               clean(method.get("name")))
    cases: list[ParsedCase] = []
    for res in root.iter("UnitTestResult"):
        test_name = clean(res.get("testName"))
        classname, name = methods.get((res.get("testId") or "").lower(), ("", ""))
        result = _OUTCOME.get((res.get("outcome") or "").strip().lower(), "not_run")
        message = None if result == "passed" else message_of(res.findtext("Output/ErrorInfo/Message") or "")
        cases.append(ParsedCase(classname, name or test_name, result, _duration_ms(res.get("duration")), message,
                                hints=(test_name,) if test_name else ()))
    if not cases:
        raise no_cases(LABEL)
    return ParsedReport(FORMAT, cases)
