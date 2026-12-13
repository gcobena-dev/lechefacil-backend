"""Precios de referencia del ganado en pie (para valorar el hato)

Revision ID: d9f1b3c5e7a9
Revises: c7e9a1b3d5f8
Create Date: 2026-12-11 20:00:00.000000

Additive only: livestock_prices, a price per kg and/or per head by category
(or for every category), from a date on.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d9f1b3c5e7a9"
down_revision: str | Sequence[str] | None = "c7e9a1b3d5f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "lechefacil"


def upgrade() -> None:
    op.create_table(
        "livestock_prices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("category", sa.String(10), nullable=True),
        sa.Column("price_per_kg", sa.DECIMAL(10, 4), nullable=True),
        sa.Column("price_per_head", sa.DECIMAL(12, 2), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "price_per_kg IS NOT NULL OR price_per_head IS NOT NULL",
            name="ck_livestock_prices_some_price",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_livestock_prices_tenant_date",
        "livestock_prices",
        ["tenant_id", "date"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("idx_livestock_prices_tenant_date", "livestock_prices", schema=SCHEMA)
    op.drop_table("livestock_prices", schema=SCHEMA)
