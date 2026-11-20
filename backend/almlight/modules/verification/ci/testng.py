"""TestNG ``testng-results.xml``.

Every ``<test-method>`` below a ``<class>`` is a case (classname = the class, name = the method); configuration methods
(``is-config="true"``: setup and teardown) are not tests and are only counted. PASS passed, FAIL failed, SKIP skipped.
Data-provider repeats are several cases of one name and merge by severity on import.
"""
from __future__ import annotations

from almlight.modules.verification.ci.model import ParsedCase, ParsedReport, clean, message_of, no_cases, to_ms
from almlight.modules.verification.ci.xmlsafe import load_root

FORMAT = "testng"
LABEL = "TestNG XML"
_STATUS = {"PASS": "passed", "FAIL": "failed", "SKIP": "skipped"}


def parse_testng(content: bytes) -> ParsedReport:
    root = load_root(content, FORMAT, LABEL, ("testng-results",))
    cases: list[ParsedCase] = []
    ignored = 0
    for cls in root.iter("class"):
        classname = clean(cls.get("name"))
        for method in cls.findall("test-method"):
            if (method.get("is-config") or "").lower() == "true":
                ignored += 1
                continue
            result = _STATUS.get((method.get("status") or "").upper(), "not_run")
            message = None
            exc = method.find("exception")
            if exc is not None:
                message = message_of(exc.findtext("message") or "") or message_of(exc.get("class"))
            cases.append(ParsedCase(classname, clean(method.get("name")), result,
                                    to_ms(method.get("duration-ms"), 1.0), message))
    if not cases:
        raise no_cases(LABEL)
    return ParsedReport(FORMAT, cases, {}, {"setup_teardown": ignored} if ignored else {})
