"""Add da_topic_sandbox_lease table for cross-segment per-topic sandbox reuse.

Revision ID: 20261229_000059
Revises: 20261228_000058
Create Date: 2026-12-29 00:00:00
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect

revision = "20261229_000059"
down_revision = "20261228_000058"
branch_labels = depends_on = None

LEASE_TABLE = "da_topic_sandbox_lease"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if not inspector.has_table(LEASE_TABLE):
        op.execute(
            """
            CREATE TABLE IF NOT EXISTS da_topic_sandbox_lease (
                topic_id VARCHAR(64) NOT NULL,
                capability VARCHAR(32) NOT NULL,
                provider VARCHAR(32) NOT NULL DEFAULT 'docker',
                sandbox_id VARCHAR(128) NULL,
                creation_id VARCHAR(64) NOT NULL,
                owner_run_id VARCHAR(64) NULL,
                unverified_run_id VARCHAR(64) NULL,
                lease_expires_at DATETIME(6) NULL,
                last_used_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
                status VARCHAR(32) NOT NULL DEFAULT 'idle',
                updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
                PRIMARY KEY (topic_id, capability),
                KEY idx_da_sandbox_lease_status_used (status, provider, last_used_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
