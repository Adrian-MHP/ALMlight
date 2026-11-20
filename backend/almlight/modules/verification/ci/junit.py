"""JUnit XML (the de-facto CI result format; GoogleTest, CTest, pytest, Jest and Mocha reporters write it too).

Mapping (docs/09 section 9.3): ``<failure>`` and a plain ``<error>`` -> failed, ``<error type="blocked">`` -> blocked,
``<skipped type="not_run">`` -> not run (no verdict), any other ``<skipped>`` -> skipped (its message is the comment),
otherwise passed. A case without ``time`` has an unknown duration.
"""
from __future__ import annotations

from typing import Any

from almlight.core.errors import ValidationFailed
from almlight.modules.verification.ci.model import ParsedCase, ParsedReport, invalid, message_of, to_ms
from almlight.modules.verification.ci.xmlsafe import XmlInvalid, safe_xml

FORMAT = "junit"
LABEL = "JUnit XML"
NO_CASES = "The JUnit file contains no <testcase> elements"


def suite_properties(root: Any) -> dict[str, str]:
    """``<property>`` values of ``<testsuites>`` and its first ``<testsuite>`` (the latter wins)."""
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    found: dict[str, str] = {}
    for node in (root, suite):
        if node is None:
            continue
        for prop in node.findall("properties/property"):
            value = (prop.get("value") if prop.get("value") is not None else prop.text) or ""
            if prop.get("name") and value.strip():
                found[prop.get("name")] = value.strip()
    return found


def _case(case: Any) -> ParsedCase:
    failure, error, skip = case.find("failure"), case.find("error"), case.find("skipped")
    message: str | None = None
    if failure is not None or error is not None:
        node = failure if failure is not None else error
        result = "blocked" if failure is None and error.get("type") == "blocked" else "failed"
        message = message_of(node.get("message") or (node.text or ""))
    elif skip is not None:
        result = "not_run" if skip.get("type") == "not_run" else "skipped"
        if result == "skipped":
            message = message_of(skip.get("message") or (skip.text or ""))
    else:
        result = "passed"
    duration = None if result == "not_run" else to_ms(case.get("time"))
    return ParsedCase(classname=(case.get("classname") or "").strip(), name=(case.get("name") or "").strip(),
                      result=result, duration_ms=duration, message=message)


def parse_junit(content: bytes) -> ParsedReport:
    try:
        root = safe_xml(content)
    except XmlInvalid as exc:
        raise invalid(LABEL, FORMAT, exc) from None
    cases = [_case(c) for c in root.iter("testcase")]
    if not cases:
        raise ValidationFailed(NO_CASES, {"reason": "no_cases"})
    return ParsedReport(FORMAT, cases, suite_properties(root))
