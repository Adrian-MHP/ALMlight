from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, false
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from almlight.core.db import Base, created_at_col, uuid_pk

RESULTS = ("not_run", "passed", "failed", "blocked", "skipped")
# where a record came from; ``baseline`` always means pinned to that baseline's version; ``run`` means the case was
# taken from an earlier run (``source_item_id`` is that run) and enters at the head, unpinned
SOURCES = ("manual", "query", "document", "baseline", "import", "run")


class TestRecord(Base):
    """Result of one test case in one test run.

    The record fixes the test case version it executes (``test_case_version_no``) as soon as it is ``pinned`` (selected
    from a baseline, or frozen on request) or has a result; before that it follows the head. ``source``,
    ``source_item_id`` and ``baseline_id`` say how the case got into the run (``source_item_id`` is the specification
    for ``document`` and ``baseline``, the earlier run for ``run``), ``position`` keeps the order of the specification
    it was taken from (NULL = order by item sequence).
    """

    __tablename__ = "test_records"
    __table_args__ = (UniqueConstraint("run_id", "test_case_id", name="uq_test_records_run_case"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    test_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    test_case_version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    test_case_revision: Mapped[str] = mapped_column(String(8), nullable=False)
    result: Mapped[str] = mapped_column(String(16), nullable=False, default="not_run")
    comment: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    defect_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("items.id"))
    executed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    step_results: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    position: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual", server_default="manual")
    source_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("items.id", ondelete="SET NULL"), index=True
    )
    baseline_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("baselines.id", ondelete="SET NULL"), index=True
    )
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[datetime] = created_at_col()
