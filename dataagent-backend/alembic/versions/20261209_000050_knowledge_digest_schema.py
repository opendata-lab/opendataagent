"""Knowledge digest schema: taxonomy, semantic catalog fields, and proposal snapshots.

Revision ID: 20261209_000050
Revises: 20261203_000049
Create Date: 2026-12-09 00:00:00

Design: docs/design/2026-12-09-knowledge-digest-design.md.
Plan: docs/plans/2026-12-09-knowledge-digest-plan.md (§1).

Every DDL step checks current schema state first so re-running after a partial
MySQL implicit-commit failure is idempotent. All new columns on
da_agent_experience are nullable or carry defaults so older binaries can keep
running on the migrated schema.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql

revision = "20261209_000050"
down_revision = "20261203_000049"
branch_labels = None
depends_on = None

EXPERIENCE_TABLE = "da_agent_experience"
TOPIC_TABLE = "da_agent_topic"

_MEDIUMTEXT = sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if inspector.has_table(EXPERIENCE_TABLE):
        existing_columns = {col["name"] for col in inspector.get_columns(EXPERIENCE_TABLE)}
        new_columns = [
            sa.Column("domain", sa.String(64), nullable=True, comment="业务域，如交易/调度"),
            sa.Column("canonical_subject", sa.String(80), nullable=True, comment="业务对象/概念"),
            sa.Column("claim_key", sa.String(80), nullable=True, comment="业务对象下的具体结论或方法标识"),
            sa.Column("entry_type", sa.String(32), nullable=True, comment="知识顶层分类"),
            sa.Column("subtype", sa.String(32), nullable=True, comment="知识子分类"),
            sa.Column("operation", sa.String(16), nullable=False, server_default="add", comment="add | update | deprecate"),
            sa.Column("target_experience_id", sa.String(64), nullable=True, comment="update/deprecate 目标条目 ID"),
            sa.Column("dedup_key", sa.String(64), nullable=True, comment="scope+subject+claim_key 去重哈希"),
            sa.Column("meta_json", _MEDIUMTEXT, nullable=True, comment="结构化证据、适用范围与子字段 JSON"),
            sa.Column("review_decision", sa.String(24), nullable=True, comment="applied | retired | rejected"),
            sa.Column("reviewed_at", sa.DateTime(), nullable=True, comment="审核处理时间（UTC）"),
            sa.Column("original_proposal_json", _MEDIUMTEXT, nullable=True, comment="总结入库时捕获的脱敏原始提案快照 JSON"),
            sa.Column("target_before_json", _MEDIUMTEXT, nullable=True, comment="update/deprecate 审批前目标条目快照 JSON"),
        ]
        for col in new_columns:
            if col.name not in existing_columns:
                op.add_column(EXPERIENCE_TABLE, col)

        inspector = inspect(bind)
        existing_indexes = {idx["name"] for idx in inspector.get_indexes(EXPERIENCE_TABLE)}
        new_indexes = [
            ("idx_da_agent_experience_domain_subject", ["status", "domain", "canonical_subject"]),
            ("idx_da_agent_experience_target", ["target_experience_id"]),
            ("idx_da_agent_experience_dedup", ["scope", "agent_id", "dedup_key"]),
        ]
        for idx_name, cols in new_indexes:
            if idx_name not in existing_indexes:
                op.create_index(idx_name, EXPERIENCE_TABLE, cols)

    inspector = inspect(bind)
    if inspector.has_table(TOPIC_TABLE):
        topic_columns = {col["name"] for col in inspector.get_columns(TOPIC_TABLE)}
        if "digest_context_json" not in topic_columns:
            op.add_column(
                TOPIC_TABLE,
                sa.Column(
                    "digest_context_json",
                    _MEDIUMTEXT,
                    nullable=True,
                    comment="知识总结运行上下文与统计 JSON（mode/day/run_day/source_task_ids/counts）",
                ),
            )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
