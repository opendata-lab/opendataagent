"""Let administrators defer tool declarations per MCP server."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "20261214_000054"
down_revision = "20261213_000053"
branch_labels = depends_on = None


def upgrade() -> None:
    columns = {col["name"] for col in inspect(op.get_bind()).get_columns("da_mcp_server")}
    if "deferred" not in columns:
        op.add_column(
            "da_mcp_server",
            sa.Column("deferred", sa.Boolean(), nullable=False, server_default=sa.false(), comment="是否按需加载 MCP 工具"),
        )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
