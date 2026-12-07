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
    # Only real calendar days: to_date() is lenient (00/01/2008 -> 2008-01-01,
    # 31/02 -> 03/03), so the day is rebuilt from its parts with make_date()
    # and kept only when it round-trips. Every cast and make_date() call sits
    # behind a CASE guard, so a malformed `fecha` yields NULL, never an error
    # (same rule as parse_scale_date in Python).
    op.execute(
        r"""
        UPDATE lechefacil.scale_device_records AS r
           SET record_date = CASE
                 WHEN p.d BETWEEN 1 AND 31 AND p.m BETWEEN 1 AND 12 AND p.y >= 1
                 THEN CASE
                        WHEN extract(month FROM make_date(p.y, p.m, 1) + (p.d - 1)) = p.m
                        THEN make_date(p.y, p.m, 1) + (p.d - 1)
                      END
               END
          FROM (
                SELECT id,
                       CASE WHEN fecha ~ '^ *\d{1,2}/\d{1,2}/\d{4} *$'
                            THEN split_part(btrim(fecha), '/', 1)::int END AS d,
                       CASE WHEN fecha ~ '^ *\d{1,2}/\d{1,2}/\d{4} *$'
                            THEN split_part(btrim(fecha), '/', 2)::int END AS m,
                       CASE WHEN fecha ~ '^ *\d{1,2}/\d{1,2}/\d{4} *$'
                            THEN split_part(btrim(fecha), '/', 3)::int END AS y
                  FROM lechefacil.scale_device_records
                 WHERE record_date IS NULL
               ) AS p
         WHERE r.id = p.id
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
