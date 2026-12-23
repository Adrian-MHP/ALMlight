"""projects: default information classification (marking)

One nullable column, no default and no backfill: every existing project stays unmarked (NULL), so nothing about an
existing project or its exports changes until a manager sets a marking.

Revision ID: f8a9b0c1d2e3
Revises: e3c4d5f6a7b8
Create Date: 2026-12-14 09:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'f8a9b0c1d2e3'
down_revision: str | None = 'e3c4d5f6a7b8'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('projects', sa.Column('marking', sa.String(length=50), nullable=True))


def downgrade() -> None:
    op.drop_column('projects', 'marking')
