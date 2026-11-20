"""Robot Framework ``output.xml`` (RF 7 ``elapsed``; older ``starttime`` / ``endtime`` are read too).

Read as a stream: a finished ``<test>`` is turned into a case and cleared, so memory stays flat however deep the keyword
trees are (the element and depth caps of :mod:`xmlsafe` still apply). classname = the dotted path of the enclosing
suite names, name = the test's name; ids are tried as ``Suite.Sub.Test Name`` and then ``Test Name``. The tags of a
test are searched for item keys (the Robot idiom for linking a test to a requirement or test case). Keywords, setup and
teardown are ignored. ``<suite><metadata><item name="build">`` of the outermost suite supplies build and environment.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from almlight.modules.verification.ci.model import ParsedCase, ParsedReport, clean, invalid, message_of, no_cases, to_ms
from almlight.modules.verification.ci.xmlsafe import XmlInvalid, iter_xml

FORMAT = "robot"
LABEL = "Robot Framework output.xml"
_STATUS = {"PASS": "passed", "FAIL": "failed", "SKIP": "skipped", "NOT RUN": "not_run"}


def _stamp(text: str | None) -> datetime | None:
    try:
        return datetime.strptime((text or "").strip(), "%Y%m%d %H:%M:%S.%f")
    except ValueError:
        return None


def _duration_ms(status: Any) -> int | None:
    if status.get("elapsed") is not None:  # RF 7: seconds
        return to_ms(status.get("elapsed"))
    start, end = _stamp(status.get("starttime")), _stamp(status.get("endtime"))
    return to_ms((end - start).total_seconds()) if start and end else None


def _case(test: Any, suites: list[str]) -> ParsedCase:
    status = test.find("status")
    result, message, duration = "not_run", None, None
    if status is not None:
        result = _STATUS.get((status.get("status") or "").strip().upper(), "not_run")
        message = message_of(status.text or "") if result != "passed" else None
        duration = _duration_ms(status)
    tags = tuple(t for tag in test.findall("tags/tag") if (t := clean(tag.text)))
    return ParsedCase(".".join(s for s in suites if s), clean(test.get("name")), result, duration, message, hints=tags)


def _metadata(suite: Any) -> dict[str, str]:
    found: dict[str, str] = {}
    for item in suite.findall("metadata/item"):
        name, value = clean(item.get("name")).lower(), clean(item.text)
        if name in ("build", "environment") and value:
            found[name] = value
    return found


def parse_robot(content: bytes) -> ParsedReport:
    suites: list[str] = []
    cases: list[ParsedCase] = []
    properties: dict[str, str] = {}
    first = True
    in_statistics = False
    try:
        for event, el in iter_xml(content):
            if first:
                first = False
                if el.tag != "robot":
                    raise invalid(LABEL, FORMAT, f"the root element is <{el.tag}>, expected <robot>")
            if el.tag == "statistics":  # its <suite><stat> entries are no suites
                in_statistics = event == "start"
            elif in_statistics:
                continue
            elif el.tag == "suite":
                if event == "start":
                    suites.append(clean(el.get("name")))
                else:
                    if len(suites) == 1:
                        properties = _metadata(el)
                    suites.pop()
            elif el.tag == "test" and event == "end":
                cases.append(_case(el, suites))
                el.clear()
    except XmlInvalid as exc:
        raise invalid(LABEL, FORMAT, exc) from None
    if not cases:
        raise no_cases(LABEL)
    return ParsedReport(FORMAT, cases, properties)
