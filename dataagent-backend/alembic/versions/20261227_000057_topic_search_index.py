"""Add composite index on da_agent_topic(user_id, agent_id, updated_at) for topic search.

Revision ID: 20261227_000057
Revises: 20261220_000056
Create Date: 2026-12-27 00:00:00
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect

revision = "20261227_000057"
down_revision = "20261220_000056"
branch_labels = depends_on = None

TOPIC_TABLE = "da_agent_topic"
TOPIC_USER_AGENT_INDEX = "idx_da_agent_topic_user_agent_updated"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if not inspector.has_table(TOPIC_TABLE):
        return
    existing = {str(idx.get("name") or "") for idx in inspector.get_indexes(TOPIC_TABLE)}
    if TOPIC_USER_AGENT_INDEX not in existing:
        op.create_index(
            TOPIC_USER_AGENT_INDEX,
            TOPIC_TABLE,
            ["user_id", "agent_id", "updated_at"],
        )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
