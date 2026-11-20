"""The one XML reader for every CI format: defusedxml (no entities, no external references) plus caps on the number
of elements and their nesting, so that a small file cannot make the server build millions of elements.

Entity expansion ("billion laughs") and external entities are refused by defusedxml itself; what it does not
bound is plain volume: 20 MB of ``<a/>`` is about five million elements. :func:`iter_xml` counts start tags and depth
while the file is read and stops at the first excess, after at most one read chunk of surplus.
"""
from __future__ import annotations

import io
from collections.abc import Iterator
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import iterparse

from almlight.core.errors import ValidationFailed
from almlight.modules.verification.ci.model import invalid
from almlight.modules.verification.limits import MAX_XML_DEPTH, MAX_XML_ELEMENTS


class XmlInvalid(ValueError):
    """The bytes are not well-formed (or not permitted) XML; the message is the parser's."""


def too_complex() -> ValidationFailed:
    return ValidationFailed(f"The XML file is too complex (more than {MAX_XML_ELEMENTS} elements or nested deeper "
                            f"than {MAX_XML_DEPTH} levels)", {"reason": "xml_too_complex"})


def iter_xml(content: bytes) -> Iterator[tuple[str, Element]]:
    """``("start" | "end", element)`` events. Raises :class:`XmlInvalid` or, above the caps, ``ValidationFailed``
    (reason ``xml_too_complex``). A consumer that wants flat memory may ``clear()`` elements on their ``end`` event."""
    depth = count = 0
    try:
        for event, elem in iterparse(io.BytesIO(content), events=("start", "end"), forbid_dtd=False,
                                     forbid_entities=True, forbid_external=True):
            if event == "start":
                depth += 1
                count += 1
                if depth > MAX_XML_DEPTH or count > MAX_XML_ELEMENTS:
                    raise too_complex()
            else:
                depth -= 1
            yield event, elem
    except ValidationFailed:
        raise
    except Exception as exc:  # noqa: BLE001  - parse errors, forbidden entities, unknown encodings, ...
        raise XmlInvalid(str(exc)) from None


def safe_xml(content: bytes) -> Element:
    """The root element of a whole document, read under the caps."""
    root: Element | None = None
    for _event, elem in iter_xml(content):
        if root is None:
            root = elem
    if root is None:  # not reachable for a parseable file, kept so that the type holds
        raise XmlInvalid("no element found")
    return root


def peek_root(content: bytes) -> tuple[str, str]:
    """Local name and namespace of the root element, reading no further than its start tag."""
    events = iter_xml(content)
    try:
        for _event, elem in events:
            ns, _, local = elem.tag.rpartition("}")
            return local, ns.lstrip("{")
    finally:
        events.close()
    raise XmlInvalid("no element found")


def peek_root_tag(content: bytes) -> str:
    """The root element's name without its namespace."""
    return peek_root(content)[0]


def strip_namespaces(root: Element) -> Element:
    """Drop ``{namespace}`` from every tag below (and including) ``root``, in place."""
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag.startswith("{"):
            el.tag = el.tag.rpartition("}")[2]
    return root


def load_root(content: bytes, fmt: str, label: str, roots: tuple[str, ...]) -> Element:
    """The root element of a ``fmt`` file; 422 ``not_<fmt>`` if the bytes are not XML or the root is another one."""
    try:
        root = safe_xml(content)
    except XmlInvalid as exc:
        raise invalid(label, fmt, exc) from None
    local = root.tag.rpartition("}")[2] if isinstance(root.tag, str) else ""
    if local not in roots:
        raise invalid(label, fmt, f"the root element is <{local}>, expected <{'> or <'.join(roots)}>")
    return root
