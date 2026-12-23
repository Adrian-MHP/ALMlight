"""The ``derivation_model`` block of a process template: what a language model may be asked to fill in.

The template defines the **structure** — which items and links are proposed for a source item — and the model only
fills **text slots** (the title, the description or a text field of a proposed item). Everything else is constant or a
placeholder of the source, exactly as in a rule (``rules.py``). A block without ``from_model`` slots proposes nothing a
model could write, so every item entry names at least one. No block = the feature is off.

Nothing here talks to a model; ``llm.py`` does. The block is turned into one synthetic rule (``MODEL_RULE``) for the
plan engine of ``service.py``, so proposals from a model go through the same preview, digest and apply as rules.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from almlight.modules.derivation.rules import (
    ENTRY_ID,
    MAX_ENTRIES,
    NO_PLACEHOLDER_TYPES,
    NO_RULE_FIELD_TYPES,
    DerivationRule,
    ItemProposal,
    LinkProposal,
    MatchDef,
    _check_rule,
)

# The key the synthetic rule has in the engine: it cannot be a rule key (they start with a letter), so it never clashes.
MODEL_RULE = "_model"
SLOT_FIELD_TYPES = ("string", "text", "enum")
MAX_SLOTS = 8
MAX_CONTEXT = 12


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ModelItem(_Strict):
    """An item the model proposes: constants and placeholders as in a rule, and the slots the model fills in."""

    id: str = Field(pattern=ENTRY_ID)
    type: str
    identity: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, min_length=1, max_length=2000)
    description: str | None = Field(default=None, max_length=20000)
    fields: dict[str, Any] = Field(default_factory=dict)
    match: MatchDef | None = None
    from_model: list[str] = Field(min_length=1, max_length=MAX_SLOTS,
                                  description="'title', 'description' or the key of a text field")

    @model_validator(mode="after")
    def _check(self) -> ModelItem:
        if len(set(self.from_model)) != len(self.from_model):
            raise ValueError("from_model names a slot twice")
        if "title" not in self.from_model and not self.title:
            raise ValueError("needs a title (or 'title' in from_model)")
        if "title" in self.from_model and self.title:
            raise ValueError("'title' is filled by the model: remove the constant title")
        if "description" in self.from_model and self.description:
            raise ValueError("'description' is filled by the model: remove the constant description")
        for slot in self.from_model:
            if slot in self.fields:
                raise ValueError(f"'{slot}' is filled by the model: remove it from fields")
        return self


class DerivationModelDef(_Strict):
    label: str = Field(default="Proposals from a language model", min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    scope_types: list[str] = Field(default_factory=list, max_length=50)
    when: str | None = Field(default=None, max_length=1000)
    instructions: str | None = Field(default=None, max_length=600,
                                     description="A short domain hint for the model, written by the template author")
    context: list[str] = Field(default_factory=list, max_length=MAX_CONTEXT,
                               description="Fields of the source item (and 'description') the model may read, besides "
                                           "its key, type and title")
    propose: list[ModelItem | LinkProposal] = Field(min_length=1, max_length=MAX_ENTRIES)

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
            model = LinkProposal if "link" in raw else ModelItem
            try:
                out.append(model.model_validate(raw))
            except ValidationError as exc:
                raise ValueError(f"propose entry {n}: {_where(exc)}") from None
        return {**data, "propose": out}

    @property
    def items(self) -> list[ModelItem]:
        return [e for e in self.propose if isinstance(e, ModelItem)]

    @property
    def links(self) -> list[LinkProposal]:
        return [e for e in self.propose if isinstance(e, LinkProposal)]

    def to_rule(self) -> DerivationRule:
        """The block as the rule the plan engine evaluates. A slot becomes the placeholder ``{slot.<entry>.<slot>}``,
        whose value the model's validated answer supplies (``service._lookup``)."""
        entries: list[ItemProposal | LinkProposal] = []
        for e in self.propose:
            if isinstance(e, LinkProposal):
                entries.append(e)
                continue
            slots = {s: f"{{slot.{e.id}.{s}}}" for s in e.from_model}
            entries.append(ItemProposal.model_construct(
                id=e.id, type=e.type, identity=e.identity, title=slots.get("title", e.title),
                description=slots.get("description", e.description),
                fields={**e.fields, **{k: v for k, v in slots.items() if k not in ("title", "description")}},
                match=e.match))
        return DerivationRule.model_construct(key=MODEL_RULE, label=self.label, description=self.description,
                                              scope_types=self.scope_types, when=self.when, propose=entries)


def _where(exc: ValidationError) -> str:
    """The first problems of a validation error as one text: "field: message" (just the message for the whole)."""
    return "; ".join((f"{'.'.join(str(p) for p in e['loc'])}: " if e["loc"] else "")
                     + e["msg"].removeprefix("Value error, ") for e in exc.errors()[:3])


def parse_model_block(raw: Any) -> DerivationModelDef | None:
    """The block of a template or a project's model; the message says what is wrong."""
    if raw is None or isinstance(raw, DerivationModelDef):
        return raw
    if not isinstance(raw, dict):
        raise ValueError("derivation_model must be an object")
    try:
        return DerivationModelDef.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(f"derivation_model: {_where(exc)}") from None


# --- the check against the information model -------------------------------------------------------------------------


def problems(block: DerivationModelDef, template: Any) -> list[str]:
    """Everything the block says and the model cannot satisfy; empty when it fits."""
    out: list[str] = []
    known = {t.key for t in template.item_types}
    source_types = [t for t in (block.scope_types or sorted(known)) if t in known]
    for e in block.items:
        t = template.item_type(e.type)
        if t is None:
            continue  # reported by the rule check below
        if e.match is not None and e.match.field in e.from_model:
            # the model would choose which existing item is reused: its text must not decide that
            out.append(f"propose '{e.id}': match on '{e.match.field}' is not allowed, the model fills that slot and "
                       "would choose the existing item")
        for slot in e.from_model:
            if slot in ("title", "description"):
                continue
            f = t.field(slot)
            if f is None:
                out.append(f"propose '{e.id}': from_model names the unknown field '{slot}' on item type '{e.type}'")
            elif f.computed or f.type in NO_RULE_FIELD_TYPES or f.type not in SLOT_FIELD_TYPES:
                out.append(f"propose '{e.id}': from_model '{slot}' is a {f.type} field; a model fills text, string "
                           "and enum fields only")
    for name in block.context:
        if name == "description":
            continue
        found = [f for f in (template.item_type(t).field(name) for t in source_types) if f is not None]
        if not found:
            out.append(f"context: no scope type has a field '{name}'")
        elif any(f.type in NO_PLACEHOLDER_TYPES for f in found):  # a user is an id, the others are structures
            kind = next(f.type for f in found if f.type in NO_PLACEHOLDER_TYPES)
            out.append(f"context: '{name}' is a {kind} field, which cannot be sent to the model as text")
    out += _check_rule(_check_form(block, template), template)
    return out


def _check_form(block: DerivationModelDef, template: Any) -> DerivationRule:
    """The block with every slot replaced by a harmless constant, so the rule check can judge everything else
    (types, constants, links, placeholders, ``when``) with the code that judges rules."""
    entries: list[ItemProposal | LinkProposal] = []
    for e in block.propose:
        if isinstance(e, LinkProposal):
            entries.append(e)
            continue
        t = template.item_type(e.type)
        fields = dict(e.fields)
        for s in e.from_model:
            f = t.field(s) if t is not None and s not in ("title", "description") else None
            if f is not None:
                fields[s] = f.options[0].key if f.type == "enum" and f.options else "x"
        entries.append(ItemProposal.model_construct(
            id=e.id, type=e.type, identity=e.identity, title=e.title or "x",
            description=e.description, fields=fields, match=e.match))
    return DerivationRule.model_construct(key=MODEL_RULE, label=block.label, description=None,
                                          scope_types=block.scope_types, when=block.when, propose=entries)
