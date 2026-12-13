"""Store per-agent MCP tool selections. Existing profiles keep all tools."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261213_000052"
down_revision = "20261210_000051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = inspect(op.get_bind()).get_columns("da_agent_profile")
    if not any(col["name"] == "mcp_tool_selection_json" for col in columns):
        op.add_column(
            "da_agent_profile",
            sa.Column("mcp_tool_selection_json", sa.Text(), nullable=True,
                      comment="按 MCP 服务 ID 选择工具，缺少服务键表示全部"),
        )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
