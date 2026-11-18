"""test runs: where a record came from, which version it executes, and its order

Five additive columns on test_records (constant defaults: no table rewrite, no backfill). Existing rows read as
manually added, not pinned and without a position, so they sort by item sequence exactly as before.

Revision ID: e3c4d5f6a7b8
Revises: d2b3c4e5f6a7
Create Date: 2026-11-17 09:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'e3c4d5f6a7b8'
down_revision: str | None = 'd2b3c4e5f6a7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('test_records', sa.Column('position', sa.Integer(), nullable=True))
    op.add_column('test_records', sa.Column('source', sa.String(length=16), nullable=False, server_default='manual'))
    op.add_column('test_records', sa.Column('source_item_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column('test_records', sa.Column('baseline_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column('test_records', sa.Column('pinned', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_foreign_key('fk_test_records_source_item', 'test_records', 'items', ['source_item_id'], ['id'],
                          ondelete='SET NULL')
    op.create_foreign_key('fk_test_records_baseline', 'test_records', 'baselines', ['baseline_id'], ['id'],
                          ondelete='SET NULL')
    op.create_index('ix_test_records_baseline_id', 'test_records', ['baseline_id'])
    op.create_index('ix_test_records_source_item_id', 'test_records', ['source_item_id'])


def downgrade() -> None:
    op.drop_index('ix_test_records_source_item_id', table_name='test_records')
    op.drop_index('ix_test_records_baseline_id', table_name='test_records')
    op.drop_constraint('fk_test_records_baseline', 'test_records', type_='foreignkey')
    op.drop_constraint('fk_test_records_source_item', 'test_records', type_='foreignkey')
    op.drop_column('test_records', 'pinned')
    op.drop_column('test_records', 'baseline_id')
    op.drop_column('test_records', 'source_item_id')
    op.drop_column('test_records', 'source')
    op.drop_column('test_records', 'position')
