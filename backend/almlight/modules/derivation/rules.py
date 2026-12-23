"""The ``derivation_rules`` block of a process template: schema, placeholders and the check against the model.

A rule says: for every item of a scope that has one of the ``scope_types`` and matches the ``when`` query, propose
these items and links. The block is data — nothing here executes code. Text values may contain the placeholders
``{key}``, ``{title}`` and ``{field.<key>}`` of the item the rule is evaluated for (the "source"), and nothing else.

This module must not import the metamodel at module level (the metamodel imports it); the check against the model
takes the template as an argument and imports what it needs lazily.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

RULE_KEY = r"^[a-z][a-z0-9_]{0,48}$"
ENTRY_ID = r"^[a-z][a-z0-9_]{0,23}$"
MAX_RULES = 50
MAX_ENTRIES = 20
MAX_TITLE = 500
SOURCE = "source"
# field types a placeholder or a rule may not use: a user is an id, the others are structures
NO_PLACEHOLDER_TYPES = frozenset({"user", "steps", "diagram", "keyvalue"})
NO_RULE_FIELD_TYPES = frozenset({"user", "diagram"})


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class MatchDef(_Strict):
    """Reuse an existing item of the type whose ``field`` has the value this proposal renders (``title`` allowed)."""

    field: str = Field(min_length=1, max_length=60)


class ItemProposal(_Strict):
    id: str = Field(pattern=ENTRY_ID)
    type: str
    identity: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=2000)
    description: str | None = Field(default=None, max_length=20000)
    fields: dict[str, Any] = Field(default_factory=dict)
    match: MatchDef | None = None


class LinkProposal(_Strict):
    link: str
    from_: str = Field(alias="from")
    to: str
    attributes: dict[str, Any] = Field(default_factory=dict)


class DerivationRule(_Strict):
    key: str = Field(pattern=RULE_KEY)
    label: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    scope_types: list[str] = Field(default_factory=list, max_length=50)
    when: str | None = Field(default=None, max_length=1000)
    propose: list[ItemProposal | LinkProposal] = Field(min_length=1, max_length=MAX_ENTRIES)

    @model_validator(mode="before")
    @classmethod
    def _entries(cls, data: Any) -> Any:
        if not isinstance(data, dict) or not isinstance(data.get("propose"), list):
            return data
        out: list[Any] = []
        for n, raw in enumerate(data["propose"], start=1):
            if not isinstance(raw, dict):
                out.append(raw)
                continue
            model = LinkProposal if "link" in raw else ItemProposal
            try:
                out.append(model.model_validate(raw))
            except ValidationError as exc:
                where = ", ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3])
                raise ValueError(f"propose entry {n}: {where}") from None
        return {**data, "propose": out}

    @property
    def items(self) -> list[ItemProposal]:
        return [e for e in self.propose if isinstance(e, ItemProposal)]

    @property
    def links(self) -> list[LinkProposal]:
        return [e for e in self.propose if isinstance(e, LinkProposal)]


def parse_rules(raw: Any) -> list[DerivationRule]:
    """The rules of a template; every message names the rule's key."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("derivation_rules must be a list of rules")
    if len(raw) > MAX_RULES:
        raise ValueError(f"too many derivation rules: {len(raw)} (at most {MAX_RULES})")
    out: list[DerivationRule] = []
    for n, item in enumerate(raw, start=1):
        if isinstance(item, DerivationRule):
            out.append(item)
            continue
        name = item.get("key") if isinstance(item, dict) else None
        who = f"derivation rule '{name}'" if isinstance(name, str) and name else f"derivation rule #{n}"
        try:
            out.append(DerivationRule.model_validate(item))
        except ValidationError as exc:
            where = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg'].removeprefix('Value error, ')}"
                              for e in exc.errors()[:3])
            raise ValueError(f"{who}: {where}") from None
    keys = [r.key for r in out]
    for key in dict.fromkeys(keys):
        if keys.count(key) > 1:
            raise ValueError(f"duplicate derivation rule key '{key}'")
    return out


# --- placeholders -------------------------------------------------------------------------------------------------

_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]*)\}|[{}]")
_NAME = re.compile(r"^(key|title|field\.[a-z][a-z0-9_]{0,48})$")


class MissingValue(Exception):
    """A placeholder has no value on the source item: the proposal is skipped."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def placeholders(text: str) -> list[str]:
    """The placeholder names of a text; raises ``ValueError`` for anything outside the whitelist or a lone brace
    (``{{`` and ``}}`` write a brace)."""
    names: list[str] = []
    for m in _TOKEN.finditer(text):
        token = m.group(0)
        if token in ("{{", "}}"):
            continue
        if m.group(1) is None:
            raise ValueError(f"a single '{token}' in '{text[:60]}' (write '{token}{token}' for a brace)")
        if not _NAME.match(m.group(1)):
            raise ValueError(f"placeholder '{{{m.group(1)}}}' is not allowed (use {{key}}, {{title}} or "
                             "{field.<key>})")
        names.append(m.group(1))
    return names


def strings(value: Any) -> Iterator[str]:
    """Every text inside a JSON value (the values of dictionaries, the members of lists)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def render(value: Any, lookup: Callable[[str], str | None]) -> Any:
    """The value with every placeholder replaced; ``MissingValue`` when ``lookup`` has no value for one."""
    if isinstance(value, str):
        def sub(m: re.Match[str]) -> str:
            token = m.group(0)
            if token in ("{{", "}}"):
                return token[0]
            found = lookup(m.group(1))
            if found is None:
                raise MissingValue(m.group(1))
            return found

        return _TOKEN.sub(sub, value)
    if isinstance(value, dict):
        return {k: render(v, lookup) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, lookup) for v in value]
    return value


# --- the check against the information model ------------------------------------------------------------------------


def problems_by_rule(rules: list[DerivationRule], template: Any) -> dict[str, list[str]]:
    """Rule key -> everything that rule says and the model cannot satisfy (only rules with a problem)."""
    found = {rule.key: _check_rule(rule, template) for rule in rules}
    return {k: v for k, v in found.items() if v}


def check_rules(rules: list[DerivationRule], template: Any) -> list[str]:
    """The same as one list of messages, each naming the rule."""
    return [f"derivation rule '{k}': {msg}" for k, msgs in problems_by_rule(rules, template).items() for msg in msgs]


def _check_rule(rule: DerivationRule, template: Any) -> list[str]:
    out: list[str] = []
    known = {t.key for t in template.item_types}
    scope = rule.scope_types
    for t in scope:
        if t not in known:
            out.append(f"unknown item type '{t}' in scope_types")
    if rule.when:
        out += _check_when(rule.when, template)
    source_types = [t for t in (scope or sorted(known)) if t in known]
    ids: dict[str, ItemProposal] = {}
    identities: set[str] = set()
    for e in rule.items:
        out += _check_item(rule, e, template, source_types, ids, identities)
    out += _check_links(rule, template, source_types, ids)
    return out


def _check_when(when: str, template: Any) -> list[str]:
    from almlight.core.errors import DomainError
    from almlight.modules.items import query

    try:
        free_text, _ = query.parse_query(SimpleNamespace(model=template), when)  # type: ignore[arg-type]
    except DomainError as exc:
        return [f"when: {exc.message}"]
    if free_text:
        return [f"when: free text '{free_text[:40]}' is not a condition (use field:value)"]
    return []


def _field_types(template: Any, types: list[str], key: str) -> Any | None:
    for t in types:
        f = template.item_type(t).field(key)
        if f is not None:
            return f
    return None


def _check_item(rule: DerivationRule, e: ItemProposal, template: Any, source_types: list[str],
                ids: dict[str, ItemProposal], identities: set[str]) -> list[str]:
    out: list[str] = []
    who = f"propose '{e.id}'"
    if e.id == SOURCE:
        out.append(f"{who}: 'source' is reserved for the item the rule is evaluated for")
    if e.id in ids:
        out.append(f"{who}: the id is used twice")
    ids[e.id] = e
    if e.identity in identities:
        out.append(f"{who}: the identity '{e.identity}' is used by another entry")
    identities.add(e.identity)
    t = template.item_type(e.type)
    if t is None:
        return [*out, f"{who}: unknown item type '{e.type}'"]
    texts = [("identity", e.identity), ("title", e.title)] + ([("description", e.description)] if e.description else [])
    for name, text in texts:
        out += _check_text(who, name, text, template, source_types)
    if len(e.title) > MAX_TITLE and not _safe_names(e.title):
        out.append(f"{who}: the title is longer than {MAX_TITLE} characters")
    for key, value in e.fields.items():
        f = t.field(key)
        if f is None:
            out.append(f"{who}: unknown field '{key}' on item type '{e.type}'")
            continue
        if f.computed or f.type in NO_RULE_FIELD_TYPES:
            out.append(f"{who}: field '{key}' cannot be set by a rule (computed, user or diagram)")
            continue
        names = [n for s in strings(value) for n in _safe_names(s)]
        for s in strings(value):
            out += _check_text(who, f"field '{key}'", s, template, source_types)
        if not names:  # a constant: check it as the item would
            out += _check_constant(who, f"field '{key}'", [f], {key: value})
    if e.match is not None and e.match.field != "title":
        mf = t.field(e.match.field)
        if mf is None or mf.computed or mf.type in NO_RULE_FIELD_TYPES | {"text", "steps", "keyvalue"}:
            out.append(f"{who}: match field '{e.match.field}' is not a field of '{e.type}' that can be compared")
        elif e.match.field not in e.fields:
            out.append(f"{who}: match field '{e.match.field}' must be set in fields")
    return out


def _safe_names(text: str) -> list[str]:
    try:
        return placeholders(text)
    except ValueError:
        return []


def _check_text(who: str, what: str, text: str, template: Any, source_types: list[str]) -> list[str]:
    try:
        names = placeholders(text)
    except ValueError as exc:
        return [f"{who}: {what}: {exc}"]
    out: list[str] = []
    for name in names:
        if not name.startswith("field."):
            continue
        f = _field_types(template, source_types, name[6:])
        if f is None:
            out.append(f"{who}: {what}: placeholder '{{{name}}}' names a field that no scope type has")
        elif f.type in NO_PLACEHOLDER_TYPES:
            out.append(f"{who}: {what}: placeholder '{{{name}}}' names a {f.type} field, which cannot be written "
                       "into a text")
    return out


def _check_constant(who: str, what: str, defs: list[Any], values: dict[str, Any]) -> list[str]:
    from almlight.core.errors import ValidationFailed
    from almlight.modules.items.fields import normalize_fields

    for d in defs:  # these types look the value up in the database: a rule cannot set them (and a check has no session)
        if getattr(d, "computed", False) or d.type in NO_RULE_FIELD_TYPES:
            return [f"{who}: {what} cannot be set by a rule (computed, user or diagram)"]
    try:
        normalize_fields(None, defs, values)  # type: ignore[arg-type]
    except ValidationFailed as exc:
        detail = "; ".join(str(v) for v in (exc.details.get("fields") or {}).values())
        return [f"{who}: {what} has an invalid value: {detail}"]
    return []


def _check_links(rule: DerivationRule, template: Any, source_types: list[str],
                 ids: dict[str, ItemProposal]) -> list[str]:
    out: list[str] = []
    done: set[tuple[str, str, str]] = set()
    for n, link in enumerate(rule.links, start=1):
        who = f"link entry {n} ('{link.link}')"
        lt = template.link_type(link.link)
        if lt is None:
            out.append(f"{who}: unknown link type '{link.link}'")
            continue
        bad = False
        for side, ref in (("from", link.from_), ("to", link.to)):
            if ref != SOURCE and ref not in ids:
                out.append(f"{who}: '{side}' names '{ref}', which is neither 'source' nor the id of a proposed item")
                bad = True
        if link.from_ == link.to:
            out.append(f"{who}: 'from' and 'to' are the same")
            bad = True
        if bad:
            continue
        if (link.link, link.from_, link.to) in done:
            out.append(f"{who}: the same link is proposed twice")
        done.add((link.link, link.from_, link.to))
        ends_from = source_types if link.from_ == SOURCE else [ids[link.from_].type]
        ends_to = source_types if link.to == SOURCE else [ids[link.to].type]
        pairs = [(a, b) for a in ends_from for b in ends_to]
        allowed = [lt.allows(a, b) for a, b in pairs]
        if rule.scope_types or SOURCE not in (link.from_, link.to):
            wrong = next((p for p, ok in zip(pairs, allowed, strict=True) if not ok), None)
            if wrong is not None:
                out.append(f"{who}: link type '{link.link}' does not allow {wrong[0]} -> {wrong[1]}")
        elif not any(allowed):
            out.append(f"{who}: link type '{link.link}' allows none of the item types the rule can run on")
        for key, value in link.attributes.items():
            a = next((x for x in lt.attributes if x.key == key), None)
            if a is None:
                out.append(f"{who}: unknown attribute '{key}' on link type '{link.link}'")
            elif a.type in NO_RULE_FIELD_TYPES or getattr(a, "computed", False):
                out.append(f"{who}: attribute '{key}' cannot be set by a rule (computed, user or diagram)")
            else:
                for s in strings(value):
                    out += _check_text(who, f"attribute '{key}'", s, template, source_types)
                if not any(_safe_names(s) for s in strings(value)):
                    out += _check_constant(who, f"attribute '{key}'", [a], {key: value})
    return out
