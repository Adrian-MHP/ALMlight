"""xUnit.net result XML (v2 and v1): ``<assemblies>`` or ``<assembly>`` with ``<test>`` elements.

classname = ``@type``, name = ``@method``; ``@name`` (with the theory arguments) is a further id. xUnit has no
"blocked": Pass passed, Fail failed, Skip skipped. Trait values (``<trait name="..." value="TC-12"/>``) are searched for
item keys.
"""
from __future__ import annotations

from almlight.modules.verification.ci.model import ParsedCase, ParsedReport, clean, message_of, no_cases, to_ms
from almlight.modules.verification.ci.xmlsafe import load_root

FORMAT = "xunit"
LABEL = "xUnit.net XML"
_RESULT = {"pass": "passed", "fail": "failed", "skip": "skipped", "notrun": "not_run"}


def parse_xunit(content: bytes) -> ParsedReport:
    root = load_root(content, FORMAT, LABEL, ("assemblies", "assembly"))
    cases: list[ParsedCase] = []
    for test in root.iter("test"):
        result = _RESULT.get((test.get("result") or "").strip().lower(), "not_run")
        message = None
        if result == "failed":
            message = message_of(test.findtext("failure/message") or "")
        elif result == "skipped":
            message = message_of(test.findtext("reason") or "")
        full = clean(test.get("name"))
        method = clean(test.get("method")) or full
        traits = tuple(v for t in test.findall("traits/trait") if (v := clean(t.get("value"))))
        cases.append(ParsedCase(clean(test.get("type")), method, result, to_ms(test.get("time")), message,
                                hints=((full,) if full else ()) + traits, ids=(full,) if full else ()))
    if not cases:
        raise no_cases(LABEL)
    return ParsedReport(FORMAT, cases)
