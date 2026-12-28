"""Add MySQL 8 ngram FULLTEXT indexes and topic search composite index.

Revision ID: 20261227_000057
Revises: 20261220_000056
Create Date: 2026-12-27 00:00:00

Note: Adding the first FULLTEXT index on da_agent_message rebuilds the table
(InnoDB adds the hidden FTS_DOC_ID column). MySQL ngram_token_size must remain
at its default value of 2 so two-character Chinese terms match as expected.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect

revision = "20261227_000057"
down_revision = "20261220_000056"
branch_labels = depends_on = None

TOPIC_TABLE = "da_agent_topic"
MESSAGE_TABLE = "da_agent_message"
TOPIC_USER_AGENT_INDEX = "idx_da_agent_topic_user_agent_updated"
TOPIC_TITLE_FT_INDEX = "idx_da_agent_topic_title_ft"
MESSAGE_CONTENT_FT_INDEX = "idx_da_agent_message_content_ft"


def _index_names(inspector, table: str) -> set[str]:
    if not inspector.has_table(table):
        return set()
    return {str(idx.get("name") or "") for idx in inspector.get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    if inspector.has_table(TOPIC_TABLE):
        topic_indexes = _index_names(inspector, TOPIC_TABLE)
        if TOPIC_USER_AGENT_INDEX not in topic_indexes:
            op.create_index(
                TOPIC_USER_AGENT_INDEX,
                TOPIC_TABLE,
                ["user_id", "agent_id", "updated_at"],
            )
        if bind.dialect.name == "mysql" and TOPIC_TITLE_FT_INDEX not in topic_indexes:
            op.execute(
                f"CREATE FULLTEXT INDEX {TOPIC_TITLE_FT_INDEX} "
                f"ON {TOPIC_TABLE} (title) WITH PARSER ngram"
            )

    inspector = inspect(bind)
    if bind.dialect.name == "mysql" and inspector.has_table(MESSAGE_TABLE):
        message_indexes = _index_names(inspector, MESSAGE_TABLE)
        if MESSAGE_CONTENT_FT_INDEX not in message_indexes:
            op.execute(
                f"CREATE FULLTEXT INDEX {MESSAGE_CONTENT_FT_INDEX} "
                f"ON {MESSAGE_TABLE} (content) WITH PARSER ngram"
            )


def downgrade() -> None:
    raise RuntimeError(
        "Restore the pre-upgrade backup (scripts/restore-db.sh) with the matching application version"
    )
