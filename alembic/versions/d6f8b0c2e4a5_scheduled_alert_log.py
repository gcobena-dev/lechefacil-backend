"""Log of the scheduled alerts already sent

Revision ID: d6f8b0c2e4a5
Revises: c5e7a9b1d3f4
Create Date: 2026-12-06 00:00:04.000000

The daily scheduler notifies pregnancy checks and calvings coming up. Each
(tenant, type, animal, reference date) is notified once: the reference date
is the service date for a pregnancy check and the expected calving date for
a calving. The unique constraint also stops two server processes from
notifying the same thing twice.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d6f8b0c2e4a5"
down_revision: Union[str, Sequence[str], None] = "c5e7a9b1d3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "scheduled_alert_log",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(50), nullable=False),
        sa.Column("animal_id", sa.Uuid(), nullable=False),
        sa.Column("ref_date", sa.Date(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "tenant_id", "type", "animal_id", "ref_date", name="uq_scheduled_alert_log_key"
        ),
        schema="lechefacil",
    )


def downgrade() -> None:
    op.drop_table("scheduled_alert_log", schema="lechefacil")
