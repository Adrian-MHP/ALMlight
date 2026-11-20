"""CI result formats as adapters to one internal model (docs/09 section 9.3, ADR-0040).

``parse_report(content, fmt)`` detects the format (or checks the one the caller named) and returns a
:class:`~almlight.modules.verification.ci.model.ParsedReport`. Everything after parsing (matching to test cases,
the run, the audit entry) is :func:`almlight.modules.verification.ci_import.import_results`: one importer for all.

Detection reads no more than it must: XML by the root element (:func:`xmlsafe.peek_root`), JSON by the shape of its
first feature. An explicit format that disagrees with what the file looks like is refused (``format_mismatch``), not
guessed around.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from almlight.core.errors import ValidationFailed
from almlight.modules.io import xlsx_safe
from almlight.modules.verification.ci import cucumber, junit, nunit, robot, testng, trx, xunit
from almlight.modules.verification.ci.model import ParsedCase, ParsedReport, invalid
from almlight.modules.verification.ci.xmlsafe import XmlInvalid, peek_root
from almlight.modules.verification.limits import MAX_JSON_NODES

__all__ = ["CHOICES", "FORMATS", "ParsedCase", "ParsedReport", "detect_format", "label_for", "parse_report"]


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    kind: str  # "xml": parse(bytes) | "json": parse(decoded document)
    parse: Callable[[Any], ParsedReport]


FORMATS: dict[str, Format] = {f.key: f for f in (
    Format("junit", junit.LABEL, "xml", junit.parse_junit),
    Format("testng", testng.LABEL, "xml", testng.parse_testng),
    Format("nunit", nunit.LABEL, "xml", nunit.parse_nunit),
    Format("xunit", xunit.LABEL, "xml", xunit.parse_xunit),
    Format("trx", trx.LABEL, "xml", trx.parse_trx),
    Format("robot", robot.LABEL, "xml", robot.parse_robot),
    Format("cucumber", cucumber.LABELS["cucumber"], "json", cucumber.parse_cucumber),
    Format("behave", cucumber.LABELS["behave"], "json", cucumber.parse_behave),
)}
CHOICES = ("auto", *FORMATS)

_XML_ROOTS = {"testsuites": "junit", "testsuite": "junit", "testng-results": "testng", "test-run": "nunit",
              "test-results": "nunit", "assemblies": "xunit", "assembly": "xunit", "robot": "robot"}
_TRX_NAMESPACE = "VisualStudio/TeamTest"
_UTF8_BOM = b"\xef\xbb\xbf"
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def label_for(report_format: str) -> str:
    """Display name of a report's ``format`` (``nunit3`` and ``nunit2`` are both NUnit XML)."""
    return FORMATS[report_format.rstrip("0123456789")].label


def _kind(content: bytes) -> str | None:
    """``xml`` or ``json`` from the first significant byte."""
    if content.startswith(_UTF16_BOMS):
        return "xml"
    first = content[:64].removeprefix(_UTF8_BOM).lstrip(b" \t\r\n")[:1]
    return "xml" if first == b"<" else "json" if first in (b"[", b"{") else None


def _detect_xml(tag: str, namespace: str) -> str | None:
    if tag == "TestRun":
        return "trx" if _TRX_NAMESPACE in namespace else None
    return _XML_ROOTS.get(tag)


def _load_json(content: bytes) -> Any:
    """The JSON document (``io.xlsx_safe.load_json``: ``NaN`` / ``Infinity`` refused, node cap
    :data:`MAX_JSON_NODES`). Raises ``ValueError`` (any parse problem) or the ``ValidationFailed`` for the cap."""
    return xlsx_safe.load_json(content, max_nodes=MAX_JSON_NODES)


def detect_format(content: bytes) -> str | None:
    """The format a file looks like (``None``: not recognised or not readable as XML / JSON)."""
    kind = _kind(content)
    try:
        if kind == "xml":
            return _detect_xml(*peek_root(content))
        if kind == "json":
            return cucumber.detect_json(_load_json(content))
    except (XmlInvalid, ValueError):
        return None
    return None


def parse_report(content: bytes, fmt: str = "auto") -> ParsedReport:
    """Parse a CI result file. ``fmt`` is ``auto`` or one of :data:`FORMATS`; 422 with ``details.reason``:
    ``unknown_format`` (not recognised, or a ``fmt`` that does not exist), ``format_mismatch`` (the file looks like
    another format than the one named), ``not_<format>`` (not readable as that format), ``xml_too_complex``,
    ``json_too_complex``, ``no_cases``."""
    fmt = (fmt or "auto").strip().lower() or "auto"
    supported = ", ".join(FORMATS)
    if fmt not in CHOICES:
        raise ValidationFailed(f"Unknown result format '{fmt[:40]}' (supported: {supported})",
                               {"reason": "unknown_format", "supported": list(FORMATS)})
    kind = _kind(content)
    detected: str | None = None
    problem: Exception | None = None  # why the document could not be opened (reported by whoever must read it)
    data: Any = None
    if kind == "xml":
        try:
            detected = _detect_xml(*peek_root(content))
        except XmlInvalid as exc:
            problem = exc
    elif kind == "json":
        try:
            data = _load_json(content)
            detected = cucumber.detect_json(data)
        except ValueError as exc:
            problem = exc
    if fmt == "auto":
        if problem is not None:
            raise invalid("XML" if kind == "xml" else "JSON", "xml" if kind == "xml" else "json", problem)
        if detected is None:
            raise ValidationFailed(f"The file is not in a supported result format (supported: {supported})",
                                   {"reason": "unknown_format", "supported": list(FORMATS)})
        fmt = detected
    elif detected is not None and detected != fmt:
        raise ValidationFailed(f"The file looks like {FORMATS[detected].label}, but the format '{fmt}' was requested",
                               {"reason": "format_mismatch", "detected": detected, "requested": fmt})
    spec = FORMATS[fmt]
    if kind != spec.kind:
        raise invalid(spec.label, spec.key, f"the file is not {'an XML' if spec.kind == 'xml' else 'a JSON'} document")
    if spec.kind == "xml":
        return spec.parse(content)  # XML formats read (and report problems in) the document themselves
    if problem is not None:
        raise invalid(spec.label, spec.key, problem)
    return spec.parse(data)
