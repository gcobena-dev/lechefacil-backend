"""Real date and rejection reason on scale records

Revision ID: c5e7a9b1d3f4
Revises: b4d6f8a0c2e3
Create Date: 2026-12-06 00:00:03.000000

The scale sends `fecha` as DD/MM/YYYY text, which cannot be filtered or
sorted by date. `record_date` holds the same day as a DATE (filled here for
the records already received); `status_reason` says why a record was rejected
by the import.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c5e7a9b1d3f4"
down_revision: Union[str, Sequence[str], None] = "b4d6f8a0c2e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "scale_device_records",
        sa.Column("record_date", sa.Date(), nullable=True),
        schema="lechefacil",
    )
    op.add_column(
        "scale_device_records",
        sa.Column("status_reason", sa.String(255), nullable=True),
        schema="lechefacil",
    )
    op.execute(
        r"""
        UPDATE lechefacil.scale_device_records
           SET record_date = to_date(fecha, 'DD/MM/YYYY')
         WHERE record_date IS NULL
           AND fecha ~ '^\d{1,2}/\d{1,2}/\d{4}$'
        """
    )
    op.create_index(
        "ix_scale_device_records_tenant_device_date",
        "scale_device_records",
        ["tenant_id", "device_id", "record_date"],
        schema="lechefacil",
    )
    op.create_index(
        "ix_scale_device_records_production",
        "scale_device_records",
        ["milk_production_id"],
        schema="lechefacil",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_scale_device_records_production",
        table_name="scale_device_records",
        schema="lechefacil",
    )
    op.drop_index(
        "ix_scale_device_records_tenant_device_date",
        table_name="scale_device_records",
        schema="lechefacil",
    )
    op.drop_column("scale_device_records", "status_reason", schema="lechefacil")
    op.drop_column("scale_device_records", "record_date", schema="lechefacil")
