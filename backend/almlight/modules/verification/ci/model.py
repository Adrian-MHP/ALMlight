"""The one internal model every CI result format is parsed into (docs/09 section 9.3).

A parser knows its format and nothing about the project; everything after parsing (matching to test cases, merging,
the run, the audit entry) is :func:`almlight.modules.verification.ci_import.import_results`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from almlight.core.errors import ValidationFailed

MAX_MESSAGE = 2000  # failure / skip messages: protects against huge foreign stack traces
MAX_DURATION_MS = 2**31 - 1  # test_records.duration_ms is a 32-bit integer

# Control characters PostgreSQL text/JSON cannot take (NUL) or that mean nothing in a comment; tab, LF and CR stay.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass
class ParsedCase:
    """One executed (or not executed) test as the foreign tool reports it."""

    classname: str
    name: str
    result: str  # passed | failed | blocked | skipped | not_run
    duration_ms: int | None = None
    message: str | None = None  # cut to MAX_MESSAGE
    hints: tuple[str, ...] = ()  # extra sources searched for an item key (tags, trait values, parameter text)
    ids: tuple[str, ...] = ()  # extra automation ids tried after ``classname.name`` and ``name`` (exact)


@dataclass
class ParsedReport:
    format: str  # junit | testng | nunit3 | nunit2 | xunit | trx | robot | cucumber | behave
    cases: list[ParsedCase]
    properties: dict[str, str] = field(default_factory=dict)  # build / environment / variant candidates
    ignored: dict[str, int] = field(default_factory=dict)  # e.g. {"setup_teardown": 12, "background": 3}


def clean(value: Any) -> str:
    """Text taken from a foreign file: NUL and other control characters removed, blanks around it stripped."""
    return _CONTROL.sub("", str(value if value is not None else "")).strip()


def message_of(value: Any) -> str | None:
    """A failure or skip message: cleaned, cut to :data:`MAX_MESSAGE`, ``None`` if empty."""
    return clean(value)[:MAX_MESSAGE] or None


def to_ms(value: Any, factor: float = 1000.0) -> int | None:
    """A duration given in some unit as milliseconds (``factor`` = milliseconds per unit); unknown or out of range
    (negative, NaN, infinite, beyond 32 bits) is ``None``."""
    try:
        ms = round(float(value) * factor)
    except (ValueError, OverflowError, TypeError):  # TypeError: absent = unknown duration
        return None
    return ms if 0 <= ms <= MAX_DURATION_MS else None


def invalid(label: str, fmt: str, detail: Any) -> ValidationFailed:
    """The 422 for a file that is not (readable as) ``fmt``: ``Not a valid <label> file: <parser message>``."""
    return ValidationFailed(f"Not a valid {label} file: {str(detail)[:300]}", {"reason": f"not_{fmt}"})


def no_cases(label: str, text: str | None = None) -> ValidationFailed:
    return ValidationFailed(text or f"The {label} file contains no test cases", {"reason": "no_cases"})
