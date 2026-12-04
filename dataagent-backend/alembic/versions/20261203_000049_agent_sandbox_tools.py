"""Replace the dead da_agent_profile.allowed_tools_json with sandbox_tools_json.

Revision ID: 20261203_000049
Revises: 20261127_000048
Create Date: 2026-12-03 00:00:00

allowed_tools_json still holds Claude SDK era lists (for example the built-in
agents' ["Read", "LS", "Glob", "Grep"]) that Pi never read. Reusing the column
would silently remove tools from existing agents, so it is dropped and the new
per-agent sandbox tool selection gets its own column. NULL or [] means all
seven Pi sandbox tools, so existing agents keep their current behavior.
Every DDL step checks the current schema first so a re-run is idempotent.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261203_000049"
down_revision = "20261127_000048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {col["name"] for col in inspect(op.get_bind()).get_columns("da_agent_profile")}
    if "sandbox_tools_json" not in columns:
        op.add_column(
            "da_agent_profile",
            sa.Column("sandbox_tools_json", sa.Text(), nullable=True, comment="沙箱工具白名单JSON，空表示全部"),
        )
    if "allowed_tools_json" in columns:
        op.drop_column("da_agent_profile", "allowed_tools_json")


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
