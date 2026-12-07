"""Farm costs (feed, veterinary, labor, other) for the margin report

Revision ID: f1c3e5a7b9d2
Revises: f0b2d4e6a8c1
Create Date: 2026-12-06 19:00:00.000000

Additive only. Margins (IOFC) are computed live from these rows.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f1c3e5a7b9d2"
down_revision: Union[str, Sequence[str], None] = "f0b2d4e6a8c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "lechefacil"


def upgrade() -> None:
    op.create_table(
        "farm_costs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("amount >= 0", name="ck_farm_costs_amount"),
        sa.CheckConstraint(
            "category IN ('ALIMENTO', 'VETERINARIO', 'MANO_DE_OBRA', 'OTRO')",
            name="ck_farm_costs_category",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_farm_costs_tenant_date",
        "farm_costs",
        ["tenant_id", "date"],
        schema=SCHEMA,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_farm_costs_tenant_date", table_name="farm_costs", schema=SCHEMA)
    op.drop_table("farm_costs", schema=SCHEMA)
