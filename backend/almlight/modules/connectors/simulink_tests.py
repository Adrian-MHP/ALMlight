"""Simulink Test files (.mldatx): test definitions for the Simulink connector, result sets for the CI import — read
from the package like the models, no MATLAB on the server.

Both are MATLAB data export packages (content type ``application/vnd.mathworks.matlab.data-export``):

* **Test file.** The package relationship ``…/SimulinkTest/2014/relationships/testcase`` names the file's top suite
  ``TS_<uuid>/TestSuiteInfo.xml`` (root ``TestSuiteDefinition``); the relationships of each suite name its
  sub-suites and its test cases ``TC_<uuid>.xml`` (root ``TestCaseDefinition``). A test case has a name, a
  description, whether it is enabled, the system under test (model and harness) and the UUID Simulink Test gives
  it — stable across renames and moves, so it is the test case's identity. Its requirement links are in the test
  file's link set ``<file>~mldatx.slmx`` (older files: ``<file>.slmx``), items by test case UUID.
* **Results** (exported from the Test Manager or ``sltest.testmanager.exportResults``). The relationship
  ``…/relationships/resultset`` names ``ResultSet_<n>.xml``; below it ``TestSuiteResult_<n>`` parts per file and
  suite and ``TestCaseResult_<n>`` parts per test case. A test case result has the test case's UUID, counters
  (results, passed, failed, disabled, incomplete), the duration in seconds and the cause of a failure.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element as XmlElement

from almlight.core.errors import ValidationFailed
from almlight.modules.connectors.simulink import _clip, _Package

DATA_EXPORT = "application/vnd.mathworks.matlab.data-export"
REL_TESTCASE = "/SimulinkTest/2014/relationships/testcase"
REL_RESULTSET = "/SimulinkTest/2014/relationships/resultset"
MAX_CASES = 20_000
MAX_DEPTH = 40
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass
class TestCaseDef:
    uuid: str
    name: str
    suites: list[str]                     # the test file's top suite first
    description: str = ""
    enabled: bool = True
    system: str = ""                      # model under test
    harness: str = ""


@dataclass
class TestFile:
    name: str                             # file stem
    uuid: str | None
    release: str | None
    cases: list[TestCaseDef] = field(default_factory=list)


@dataclass
class CaseResult:
    uuid: str
    name: str
    suites: list[str]
    result: str                           # passed | failed | blocked | skipped | not_run
    duration_s: float | None
    message: str


def _text(el: XmlElement | None, path: str) -> str:
    value = el.findtext(path) if el is not None else None
    return _CONTROL.sub("", value or "").strip()


def package_kind(pkg: _Package) -> str | None:
    """``tests`` (a test file), ``results`` (a result set) or ``None``."""
    types = [t for t, _ in pkg.rels()]
    if any(t.endswith(REL_RESULTSET) for t in types):
        return "results"
    if any(t.endswith(REL_TESTCASE) for t in types):
        return "tests"
    return None


def read_testfile(data: bytes, filename: str) -> TestFile:
    """The test cases of a Simulink Test file, with the suites they are in."""
    pkg = _Package(data, filename or "The test file")
    ctype, release = pkg.content_type()
    kind = package_kind(pkg) if ctype in (DATA_EXPORT, None) else None
    if kind == "results":
        raise ValidationFailed(f"{filename} holds Simulink Test results, not test cases — import it as a test run "
                               "(Test runs → Import CI results)")
    if kind != "tests":
        raise ValidationFailed(f"{filename} is not a Simulink Test file (.mldatx)")
    out = TestFile(name=_stem(filename), uuid=None, release=release)
    seen: set[str] = set()

    def walk(part: str, suites: list[str], depth: int) -> None:
        if part in seen or depth > MAX_DEPTH or len(out.cases) >= MAX_CASES:
            return
        seen.add(part)
        root = pkg.xml(part)
        if root is None:
            return
        model = root.find("model")
        if root.tag == "TestCaseDefinition":
            uuid = _text(model, "UUID")
            if not UUID_RE.match(uuid):
                return
            sut = root.find(".//SystemUnderTest/model")
            out.cases.append(TestCaseDef(
                uuid=uuid.lower(), name=_clip(_text(model, "Name"), 300) or uuid, suites=suites,
                description=_text(model, "Description")[:20_000],
                enabled=_text(model, "Enabled").lower() != "false", system=_clip(_text(sut, "Name"), 200),
                harness=_clip(_text(sut, "HarnessName").split("%%%", 1)[0], 200)))
            return
        if root.tag != "TestSuiteDefinition":
            return
        if depth == 0:
            uuid = _text(model, "UUID")
            out.uuid = uuid.lower() if UUID_RE.match(uuid) else None
        name = _clip(_text(model, "Name"), 200) or out.name
        for _type, child in pkg.rels(part):
            walk(child, [*suites, name], depth + 1)

    for rel_type, part in pkg.rels():
        if rel_type.endswith(REL_TESTCASE):
            walk(part, [], 0)
    if len(out.cases) >= MAX_CASES:
        raise ValidationFailed(f"{filename} has more than {MAX_CASES} test cases")
    return out


def _count(model: XmlElement | None, name: str) -> int:
    value = _text(model, name)
    return int(value) if value.isdigit() and len(value) < 10 else 0


def outcome(model: XmlElement | None) -> str:
    """The result of a test case from its counters (a test case with iterations counts each iteration). Only the
    outcome code seen in result files (2: passed) is used when the counters say nothing."""
    total, passed, failed = _count(model, "TotalResults"), _count(model, "NumPassed"), _count(model, "NumFailed")
    disabled, incomplete = _count(model, "NumDisabled"), _count(model, "NumIncomplete")
    if failed:
        return "failed"
    if incomplete:
        return "blocked"
    if total and disabled == total:
        return "skipped"
    if passed and passed + disabled == total:
        return "passed"
    return "passed" if not total and _text(model, "Outcome") == "2" else "not_run"


def read_results(data: bytes, filename: str) -> tuple[list[CaseResult], dict[str, str]]:
    """The test case results of an exported result set, and its properties (``release``)."""
    pkg = _Package(data, filename or "The result file")
    ctype, release = pkg.content_type()
    if ctype not in (DATA_EXPORT, None) or package_kind(pkg) != "results":
        raise ValidationFailed(f"{filename or 'The file'} is not a Simulink Test result file (.mldatx)")
    suites: dict[str, tuple[str, str, str]] = {}            # id -> (name, parent id, type)
    case_parts: list[str] = []
    for part in sorted(pkg.names()):
        base = posixpath.basename(part)
        if re.fullmatch(r"TestSuiteResult_\d{1,12}\.xml", base):
            root = pkg.xml(part)
            if root is not None and root.tag == "TestSuiteResult":
                suites[_text(root, "id")] = (_clip(_text(root, "model/Name"), 200), _text(root, "parent"),
                                             _text(root, "type"))
        elif re.fullmatch(r"TestCaseResult_\d{1,12}\.xml", base):
            case_parts.append(part)
    if len(case_parts) > MAX_CASES:
        raise ValidationFailed(f"{filename} has more than {MAX_CASES} test case results")

    def chain(parent: str) -> list[str]:
        names: list[str] = []
        while parent in suites and len(names) < MAX_DEPTH:
            name, parent, _ = suites[parent]
            names.insert(0, name)
        return names

    results: list[CaseResult] = []
    for part in case_parts:
        root = pkg.xml(part)
        if root is None or root.tag != "TestCaseResult" or _text(root, "isIterationResult") == "true":
            continue                                         # iterations are counted in their test case's result
        model = root.find("model")
        uuid = _text(model, "TestCaseUUID").lower()
        if not UUID_RE.match(uuid):
            continue
        duration: float | None
        try:
            duration = float(_text(model, "Duration"))
        except ValueError:
            try:
                duration = float(_text(model, "EndTime")) - float(_text(model, "StartTime"))
            except ValueError:
                duration = None
        errors = root.find("messages/errors")
        message = _text(model, "CauseOfFailure") or (
            re.sub(r"\s+", " ", " ".join(errors.itertext())).strip() if errors is not None else "")
        results.append(CaseResult(uuid=uuid, name=_clip(_text(model, "Name"), 300) or uuid,
                                  suites=chain(_text(root, "parent")), result=outcome(model), duration_s=duration,
                                  message=message[:2000]))
    return results, ({"release": release} if release else {})


def _stem(name: str) -> str:
    base = posixpath.basename((name or "").replace("\\", "/"))
    return (base.rsplit(".", 1)[0] if "." in base else base).split("~", 1)[0] or "tests"
