"""Add daily_digest_key unique guard column on da_agent_topic.

Revision ID: 20261215_000055
Revises: 20261214_000054
Create Date: 2026-12-15 00:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261215_000055"
down_revision = "20261214_000054"
branch_labels = depends_on = None

TOPIC_TABLE = "da_agent_topic"
COLUMN_NAME = "daily_digest_key"
INDEX_NAME = "uq_da_agent_topic_daily_digest_key"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if not inspector.has_table(TOPIC_TABLE):
        return
    columns = {col["name"] for col in inspector.get_columns(TOPIC_TABLE)}
    if COLUMN_NAME not in columns:
        op.add_column(
            TOPIC_TABLE,
            sa.Column(
                COLUMN_NAME,
                sa.String(128),
                nullable=True,
                comment="每日知识总结唯一键（agent_id:YYYY-MM-DD），仅 daily 模式填写",
            ),
        )
    inspector = inspect(bind)
    indexes = {idx["name"] for idx in inspector.get_indexes(TOPIC_TABLE)}
    uniques = {uc["name"] for uc in inspector.get_unique_constraints(TOPIC_TABLE)}
    if INDEX_NAME not in indexes and INDEX_NAME not in uniques:
        op.create_index(INDEX_NAME, TOPIC_TABLE, [COLUMN_NAME], unique=True)


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
