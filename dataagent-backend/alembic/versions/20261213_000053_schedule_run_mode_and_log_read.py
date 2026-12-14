"""Add schedule run_mode and schedule log topic_id/read_at columns.

Revision ID: 20261213_000053
Revises: 20261213_000052
Create Date: 2026-12-13 00:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261213_000053"
down_revision = "20261213_000052"
branch_labels = None
depends_on = None


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = inspect(op.get_bind())
    return any(col.get("name") == column_name for col in inspector.get_columns(table_name))


def upgrade() -> None:
    if not _has_column("da_agent_message_schedule", "run_mode"):
        op.add_column(
            "da_agent_message_schedule",
            sa.Column(
                "run_mode",
                sa.String(length=32),
                nullable=False,
                server_default="current_topic",
                comment="执行模式：current_topic 回到当前会话 / new_topic 每次新开会话",
            ),
        )

    added_topic_id = False
    if not _has_column("da_agent_message_schedule_log", "topic_id"):
        op.add_column(
            "da_agent_message_schedule_log",
            sa.Column("topic_id", sa.String(length=64), nullable=True, comment="本次执行落地的会话ID"),
        )
        added_topic_id = True

    if not _has_column("da_agent_message_schedule_log", "read_at"):
        op.add_column(
            "da_agent_message_schedule_log",
            sa.Column("read_at", sa.DateTime(), nullable=True, comment="用户查看该执行记录的UTC时间，NULL表示未读"),
        )

    if added_topic_id:
        op.execute(
            """
            UPDATE da_agent_message_schedule_log l
            JOIN da_agent_message_schedule s ON s.schedule_id = l.schedule_id
            SET l.topic_id = s.topic_id
            WHERE l.topic_id IS NULL
            """
        )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
