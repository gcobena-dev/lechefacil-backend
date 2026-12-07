"""Record which user registered productions, deliveries, health records and events

Revision ID: a3c5e7f9b1d2
Revises: f3b8d1e6c2a7
Create Date: 2026-12-06 00:00:01.000000

`recorded_by` is the id of the user that created the row. It is nullable:
rows created before this column, and the ones created by the scale itself,
have no user. /dashboard/worker-progress counts a worker's own records with it.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3c5e7f9b1d2"
down_revision: Union[str, Sequence[str], None] = "f3b8d1e6c2a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("milk_productions", "milk_deliveries", "health_records", "animal_events")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table,
            sa.Column("recorded_by", sa.Uuid(as_uuid=True), nullable=True),
            schema="lechefacil",
        )
    op.create_index(
        "ix_milk_productions_tenant_recorded_by_date",
        "milk_productions",
        ["tenant_id", "recorded_by", "date"],
        schema="lechefacil",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_milk_productions_tenant_recorded_by_date",
        table_name="milk_productions",
        schema="lechefacil",
    )
    for table in TABLES:
        op.drop_column(table, "recorded_by", schema="lechefacil")
