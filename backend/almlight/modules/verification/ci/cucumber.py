"""Cucumber JSON (the ``json`` formatter of Cucumber JVM / JS / Ruby) and behave's ``-f json``.

A scenario is a case: classname = the feature's name, name = the scenario's name (outline examples repeat the name and
merge by severity on import). Backgrounds are not tests and are only counted. The tags of the scenario and its feature
(``@TC-12`` -> ``TC-12``) are searched for item keys.

The result is derived from all steps: any failed or ambiguous step -> failed; else any undefined or pending step ->
blocked; else all skipped -> skipped; else passed (no steps at all -> not run). The message is the first step error, the
duration the sum of the step durations: nanoseconds in Cucumber JSON, seconds in behave.
"""
from __future__ import annotations

from typing import Any

from almlight.modules.verification.ci.model import ParsedCase, ParsedReport, clean, invalid, message_of, no_cases, to_ms

LABELS = {"cucumber": "Cucumber JSON", "behave": "behave JSON"}
_UNITS = {"cucumber": 1e-6, "behave": 1000.0}  # milliseconds per unit of a step duration


def detect_json(data: Any) -> str | None:
    """``cucumber`` (features with ``elements`` and ``uri``), ``behave`` (``elements`` and ``location``, no ``uri``)."""
    if isinstance(data, list):
        for feature in data:
            if isinstance(feature, dict) and "elements" in feature:
                if "uri" in feature:
                    return "cucumber"
                if "location" in feature:
                    return "behave"
    return None


def _tags(node: Any) -> list[str]:
    out = []
    tags = node.get("tags")
    for tag in tags if isinstance(tags, list) else []:
        name = clean(tag.get("name") if isinstance(tag, dict) else tag).lstrip("@")
        if name:
            out.append(name)
    return out


def _result(statuses: list[str]) -> str:
    seen = set(statuses)
    if not seen:
        return "not_run"
    if seen & {"failed", "ambiguous"}:
        return "failed"
    if seen & {"undefined", "pending"}:
        return "blocked"
    if seen <= {"skipped"}:
        return "skipped"
    if seen <= {"untested"}:
        return "not_run"
    return "passed"


def _error(value: Any) -> str | None:
    if isinstance(value, list):
        value = "\n".join(str(v) for v in value)
    return message_of(value) if value else None


def _scenario(feature: dict[str, Any], scenario: dict[str, Any], unit: float) -> ParsedCase:
    statuses: list[str] = []
    message: str | None = None
    total = 0.0
    timed = False
    steps = scenario.get("steps")
    for step in steps if isinstance(steps, list) else []:
        res = step.get("result") if isinstance(step, dict) else None
        if not isinstance(res, dict):
            continue
        statuses.append(clean(res.get("status")).lower())
        message = message or _error(res.get("error_message"))
        duration = res.get("duration")
        if isinstance(duration, int | float) and not isinstance(duration, bool):
            try:
                total += float(duration)  # an integer too large for a float is no duration
                timed = True
            except OverflowError:
                pass
    if not statuses and scenario.get("status"):  # behave scenario without step results
        statuses.append(clean(scenario.get("status")).lower())
    result = _result(statuses)
    tags = tuple(dict.fromkeys(_tags(scenario) + _tags(feature)))
    return ParsedCase(clean(feature.get("name")), clean(scenario.get("name")), result,
                      to_ms(total, unit) if timed else None, message if result in ("failed", "blocked") else None,
                      hints=tags)


def parse_cucumber(data: Any, fmt: str = "cucumber") -> ParsedReport:
    label = LABELS[fmt]
    if not isinstance(data, list):
        raise invalid(label, fmt, "expected a JSON array of features")
    cases: list[ParsedCase] = []
    backgrounds = 0
    for feature in data:
        if not isinstance(feature, dict):
            continue
        elements = feature.get("elements")
        for element in elements if isinstance(elements, list) else []:
            if not isinstance(element, dict):
                continue
            kind = clean(element.get("type")).lower() or "scenario"
            if kind == "background":
                backgrounds += 1
            elif kind in ("scenario", "scenario_outline"):
                cases.append(_scenario(feature, element, _UNITS[fmt]))
    if not cases:
        raise no_cases(label)
    return ParsedReport(fmt, cases, {}, {"background": backgrounds} if backgrounds else {})


def parse_behave(data: Any) -> ParsedReport:
    return parse_cucumber(data, "behave")
