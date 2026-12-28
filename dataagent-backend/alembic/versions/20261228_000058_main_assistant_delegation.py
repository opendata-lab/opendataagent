"""Add main-assistant parent/child delegation, routing, and quote columns.

Revision ID: 20261228_000058
Revises: 20261227_000057
Create Date: 2026-12-28 00:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261228_000058"
down_revision = "20261227_000057"
branch_labels = depends_on = None

TOPIC_TABLE = "da_agent_topic"
TOPIC_PARENT_INDEX = "idx_da_agent_topic_parent_updated"
TASK_TABLE = "da_agent_task"
TASK_DELEGATION_UNIQUE = "uq_da_agent_task_parent_delegation"
MESSAGE_TABLE = "da_agent_message"


def _add_column_if_missing(table: str, column: sa.Column) -> None:
    inspector = inspect(op.get_bind())
    if not inspector.has_table(table):
        return
    existing = {col["name"] for col in inspector.get_columns(table)}
    if column.name not in existing:
        op.add_column(table, column)


def _add_index_if_missing(table: str, name: str, columns: list[str], *, unique: bool = False) -> None:
    inspector = inspect(op.get_bind())
    if not inspector.has_table(table):
        return
    indexes = {str(idx.get("name") or "") for idx in inspector.get_indexes(table)}
    uniques = {str(uc.get("name") or "") for uc in inspector.get_unique_constraints(table)}
    if name not in indexes and name not in uniques:
        op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    _add_column_if_missing(
        TOPIC_TABLE,
        sa.Column("parent_topic_id", sa.String(64), nullable=True, comment="主助手父话题 ID"),
    )
    _add_index_if_missing(TOPIC_TABLE, TOPIC_PARENT_INDEX, ["parent_topic_id", "updated_at"])

    _add_column_if_missing(
        TASK_TABLE,
        sa.Column("parent_task_id", sa.String(64), nullable=True, comment="主助手父任务 ID"),
    )
    _add_column_if_missing(
        TASK_TABLE,
        sa.Column("delegation_no", sa.SmallInteger(), nullable=True, comment="本父轮第几次委派序号"),
    )
    _add_column_if_missing(
        TASK_TABLE,
        sa.Column("routing_json", sa.JSON(), nullable=True, comment="父轮委派路由、在途子任务与累计用量"),
    )
    _add_index_if_missing(
        TASK_TABLE,
        TASK_DELEGATION_UNIQUE,
        ["parent_task_id", "delegation_no"],
        unique=True,
    )

    _add_column_if_missing(
        MESSAGE_TABLE,
        sa.Column("quoted_topic_id", sa.String(64), nullable=True, comment="主用户消息引用的子话题 ID"),
    )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
