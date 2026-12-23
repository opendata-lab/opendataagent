"""Add da_agent_topic_share table and da_agent_message.fork_blocks_json column.

Revision ID: 20261220_000056
Revises: 20261215_000055
Create Date: 2026-12-20 00:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql

revision = "20261220_000056"
down_revision = "20261215_000055"
branch_labels = depends_on = None

SHARE_TABLE = "da_agent_topic_share"
MESSAGE_TABLE = "da_agent_message"
FORK_BLOCKS_COL = "fork_blocks_json"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if not inspector.has_table(SHARE_TABLE):
        op.execute(
            """
            CREATE TABLE IF NOT EXISTS da_agent_topic_share (
                share_id VARCHAR(64) NOT NULL PRIMARY KEY,
                source_topic_id VARCHAR(64) NOT NULL,
                owner_user_id BIGINT NOT NULL,
                owner_display_name VARCHAR(128) NOT NULL DEFAULT '',
                agent_id VARCHAR(64) NOT NULL,
                agent_name VARCHAR(128) NOT NULL DEFAULT '',
                title VARCHAR(255) NOT NULL DEFAULT '',
                messages_json LONGTEXT NOT NULL,
                files_json MEDIUMTEXT NOT NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY uq_share_source_topic (source_topic_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )

    inspector = inspect(bind)
    if inspector.has_table(MESSAGE_TABLE):
        columns = {col["name"] for col in inspector.get_columns(MESSAGE_TABLE)}
        if FORK_BLOCKS_COL not in columns:
            op.add_column(
                MESSAGE_TABLE,
                sa.Column(
                    FORK_BLOCKS_COL,
                    mysql.LONGTEXT(),
                    nullable=True,
                    comment="Fork 克隆助手消息的脱敏展示块 JSON（task_id 为 NULL 时使用）",
                ),
            )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
