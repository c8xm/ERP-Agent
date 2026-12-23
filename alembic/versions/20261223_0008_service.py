"""Create service tables for KnowledgeVersion."""

from alembic import op

from erp_agent.db import models

revision = "20261223_0008"
down_revision = "20261223_0007"

tables = [models.KnowledgeVersion.__table__]


def upgrade() -> None:
    for table in tables:
        table.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    for table in reversed(tables):
        table.drop(op.get_bind(), checkfirst=True)
