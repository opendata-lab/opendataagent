"""Knowledge digest schema: taxonomy, semantic catalog fields, optimistic locking, and review audit log.

Revision ID: 20261209_000050
Revises: 20261203_000049
Create Date: 2026-12-09 00:00:00

Design: docs/design/2026-12-09-knowledge-digest-design.md.
Plan: docs/plans/2026-12-09-knowledge-digest-plan.md (§1).

Every DDL step checks current schema state first so re-running after a partial
MySQL implicit-commit failure is idempotent. All new columns on
da_agent_experience are nullable or carry defaults so older binaries can keep
running on the migrated schema after quarantining incompatible pending rows.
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
REVIEW_TABLE = "da_agent_experience_review"
TOPIC_TABLE = "da_agent_topic"

_MEDIUMTEXT = sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if inspector.has_table(EXPERIENCE_TABLE):
        existing_columns = {col["name"] for col in inspector.get_columns(EXPERIENCE_TABLE)}
        new_columns = [
            sa.Column("version", sa.Integer(), nullable=False, server_default="1", comment="乐观锁递增版本号"),
            sa.Column("domain", sa.String(64), nullable=True, comment="业务域，如交易/调度"),
            sa.Column("canonical_subject", sa.String(80), nullable=True, comment="业务对象/概念"),
            sa.Column("ontology_object_id", sa.String(128), nullable=True, comment="预留 OntoFoundry 本体对象 ID"),
            sa.Column("claim_key", sa.String(80), nullable=True, comment="业务对象下的具体结论或方法标识"),
            sa.Column("entry_type", sa.String(32), nullable=True, comment="知识顶层分类"),
            sa.Column("subtype", sa.String(32), nullable=True, comment="知识子分类"),
            sa.Column("operation", sa.String(16), nullable=False, server_default="add", comment="add | update | deprecate"),
            sa.Column("target_experience_id", sa.String(64), nullable=True, comment="update/deprecate 目标条目 ID"),
            sa.Column("target_version", sa.Integer(), nullable=True, comment="提案生成时的目标版本号"),
            sa.Column("dedup_key", sa.String(64), nullable=True, comment="scope+subject+claim_key 去重哈希"),
            sa.Column("content_fingerprint", sa.String(64), nullable=True, comment="内容指纹，用于重试幂等"),
            sa.Column("meta_json", _MEDIUMTEXT, nullable=True, comment="结构化证据、适用范围与子字段 JSON"),
            sa.Column("recheck_after", sa.DateTime(), nullable=True, comment="建议复核时间（UTC）"),
            sa.Column("review_decision", sa.String(24), nullable=True, comment="applied | retired | rejected | quarantined"),
            sa.Column("reviewed_at", sa.DateTime(), nullable=True, comment="审核处理时间（UTC）"),
            sa.Column("original_proposal_json", _MEDIUMTEXT, nullable=True, comment="总结入库时捕获的脱敏原始提案快照 JSON"),
        ]
        for col in new_columns:
            if col.name not in existing_columns:
                op.add_column(EXPERIENCE_TABLE, col)

        inspector = inspect(bind)
        existing_indexes = {idx["name"] for idx in inspector.get_indexes(EXPERIENCE_TABLE)}
        new_indexes = [
            ("idx_da_agent_experience_domain_subject", ["status", "domain", "canonical_subject"]),
            ("idx_da_agent_experience_ontology", ["ontology_object_id"]),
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

    inspector = inspect(bind)
    if not inspector.has_table(REVIEW_TABLE):
        op.create_table(
            REVIEW_TABLE,
            sa.Column("review_id", sa.String(64), primary_key=True),
            sa.Column("proposal_id", sa.String(64), nullable=True, comment="被审核的提案 ID"),
            sa.Column("target_experience_id", sa.String(64), nullable=True, comment="被变更的目标条目 ID"),
            sa.Column("operation", sa.String(16), nullable=False, comment="add | update | deprecate"),
            sa.Column("decision", sa.String(24), nullable=False, comment="applied | retired | rejected | quarantined"),
            sa.Column("target_version_before", sa.Integer(), nullable=True),
            sa.Column("target_version_after", sa.Integer(), nullable=True),
            sa.Column("before_json", _MEDIUMTEXT, nullable=True, comment="变更前快照 JSON"),
            sa.Column("after_json", _MEDIUMTEXT, nullable=True, comment="变更后快照 JSON"),
            sa.Column("reviewer_user_id", sa.BigInteger(), nullable=True, comment="审核人 user_id"),
            sa.Column("reviewed_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            comment="知识库审核审计日志（只追加）",
        )
        op.create_index(
            "idx_da_agent_experience_review_target",
            REVIEW_TABLE,
            ["target_experience_id", "reviewed_at"],
        )
        op.create_index(
            "idx_da_agent_experience_review_proposal",
            REVIEW_TABLE,
            ["proposal_id"],
        )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
