"""Knowledge version history: one full snapshot per change of a live entry.

Revision ID: 20261210_000051
Revises: 20261209_000050
Create Date: 2026-12-10 00:00:00

Design: docs/design/2026-12-09-knowledge-digest-design.md (修改历史).

Additive only: a new table, nothing on da_agent_experience changes, so the
previous release keeps running on the migrated schema.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql

revision = "20261210_000051"
down_revision = "20261209_000050"
branch_labels = None
depends_on = None

TABLE = "da_agent_experience_version"

_MEDIUMTEXT = sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql")


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("experience_id", sa.String(64), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False, comment="1, 2, 3… per entry"),
        sa.Column("source", sa.String(24), nullable=False, comment="baseline | created | approved | edited | proposal_applied | disabled | enabled | restored"),
        sa.Column("source_ref", sa.String(64), nullable=True, comment="proposal experience_id, or the restored version_no"),
        sa.Column("title", sa.String(40), nullable=False),
        sa.Column("when_text", sa.String(120), nullable=False),
        sa.Column("content", _MEDIUMTEXT, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("agent_id", sa.String(64), nullable=True),
        sa.Column("domain", sa.String(64), nullable=True),
        sa.Column("canonical_subject", sa.String(80), nullable=True),
        sa.Column("claim_key", sa.String(80), nullable=True),
        sa.Column("entry_type", sa.String(32), nullable=True),
        sa.Column("subtype", sa.String(32), nullable=True),
        sa.Column("meta_json", _MEDIUMTEXT, nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.String(255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.UniqueConstraint("experience_id", "version_no", name="uk_da_agent_experience_version"),
    )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
