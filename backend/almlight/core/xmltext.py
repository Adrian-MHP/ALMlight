"""Characters that XML 1.0 does not allow.

Text typed by a person (a marking's label, a title) can reach an XML file (an EA/XMI or ReqIF export). XML 1.0 allows
tab, line feed, carriage return, U+0020-U+D7FF, U+E000-U+FFFD and U+10000-U+10FFFF: not the other control characters,
not a lone surrogate, not U+FFFE and U+FFFF. One definition for every place that writes or checks such text.
"""

from __future__ import annotations

from typing import Any


def allowed(ch: str) -> bool:
    n = ord(ch)
    return n in (0x9, 0xA, 0xD) or 0x20 <= n <= 0xD7FF or 0xE000 <= n <= 0xFFFD or 0x10000 <= n <= 0x10FFFF


def clean(text: str) -> str:
    """The text without the characters XML 1.0 does not allow."""
    return "".join(ch for ch in text if allowed(ch))


def has_forbidden(text: str) -> bool:
    return any(not allowed(ch) for ch in text)


def clean_tree(root: Any) -> None:
    """Clean, in place, every text, tail and attribute value of an ElementTree element and its descendants: the one
    place a writer that builds a tree from user text calls before it serialises (ElementTree escapes ``<`` and ``&``
    but writes a character XML 1.0 forbids as it is, and the file no longer parses)."""
    for el in root.iter():
        if el.text:
            el.text = clean(el.text)
        if el.tail:
            el.tail = clean(el.tail)
        for key, value in list(el.attrib.items()):
            if isinstance(value, str) and has_forbidden(value):
                el.attrib[key] = clean(value)
