"""Request bodies of the verification API."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Key =Annotated[str, StringConstraints(max_length=40)]  # an item key or an item id


class SelectionQuery(BaseModel):
    """The filter of the item list: ``q`` (text), ``ql`` (query language), ``cond`` (structured conditions)."""

    model_config = ConfigDict(extra="forbid")

    q: str | None = Field(default=None, max_length=500)
    ql: str | None = Field(default=None, max_length=4000)
    cond: list[Any] = Field(default_factory=list, max_length=40)
    state: list[str] = Field(default_factory=list, max_length=50)
    type: list[str] = Field(default_factory=list, max_length=50)


class SelectionIn(BaseModel):
    """Which test cases to add to a run: by keys, from a document (live or on a baseline), or by a query."""

    model_config = ConfigDict(extra="forbid")

    source: Literal["keys", "document", "query"]
    keys: list[Key] = Field(default_factory=list, max_length=1000)
    document: str | None = Field(default=None, max_length=40)
    baseline: uuid.UUID | None = None
    query: SelectionQuery | None = None
    variant: str | None = Field(default=None, max_length=32)
    apply_variant: bool = True
    include_obsolete: bool = False
    only_released: bool = False
    pin: bool = False
    include: list[Key] | None = Field(default=None, max_length=5000)


class RemoveRecordsIn(BaseModel):
    record_ids: list[uuid.UUID] = Field(max_length=5000)


class FromTemplateIn(BaseModel):
    """Create a test run from a run template. ``baseline``: a baseline id, ``"live"`` (ignore the template's baseline)
    or omitted (use the template's)."""

    model_config = ConfigDict(extra="forbid")

    template: str = Field(max_length=40)
    title: str | None = Field(default=None, max_length=500)
    build: str | None = Field(default=None, max_length=2000)
    environment: str | None = Field(default=None, max_length=2000)
    variant: str | None = Field(default=None, max_length=32)
    planned_date: str | None = Field(default=None, max_length=32)
    parameters: list[dict[str, Any]] | dict[str, Any] | None = None
    baseline: str | None = Field(default=None, max_length=40)
    start: bool = False

    @field_validator("parameters")
    @classmethod
    def _bounded(cls, value: Any) -> Any:
        if value is not None and len(value) > 100:
            raise ValueError("at most 100 parameters")
        return value


class PreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline: str | None = Field(default=None, max_length=40)
    variant: str | None = Field(default=None, max_length=32)
