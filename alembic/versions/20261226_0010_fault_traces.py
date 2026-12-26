"""Retain minimal evidence for customer-reviewed fault cases."""

from alembic import op

from erp_agent.db.models import FaultTrace

revision = "20261226_0010"
down_revision = "20261223_0009"


def upgrade() -> None:
    FaultTrace.__table__.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    FaultTrace.__table__.drop(op.get_bind(), checkfirst=True)
