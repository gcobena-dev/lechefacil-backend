"""Qué produce la finca, engorde y propósito de cada animal

Revision ID: c7e9a1b3d5f8
Revises: b5d7f9a1c3e6
Create Date: 2026-12-11 18:00:00.000000

Additive only:
- tenant_config.milk_enabled / beef_enabled: what the farm produces. Existing
  farms keep milk on and beef off (nothing changes for them).
- tenant_config.target_sale_weight_kg: weight at which a growing animal is
  ready to sell (null = not used). min_adg_kg_day: below this daily gain
  between the last two weighings an animal "is not gaining weight".
- animals.purpose: LECHE | CARNE | DOBLE (null = the farm's default).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c7e9a1b3d5f8"
down_revision: str | Sequence[str] | None = "b5d7f9a1c3e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "lechefacil"


def upgrade() -> None:
    op.add_column(
        "tenant_configs",
        sa.Column("milk_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema=SCHEMA,
    )
    op.add_column(
        "tenant_configs",
        sa.Column("beef_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema=SCHEMA,
    )
    op.add_column(
        "tenant_configs",
        sa.Column("target_sale_weight_kg", sa.DECIMAL(6, 1), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "tenant_configs",
        sa.Column("min_adg_kg_day", sa.DECIMAL(4, 2), nullable=False, server_default="0.30"),
        schema=SCHEMA,
    )
    op.add_column("animals", sa.Column("purpose", sa.String(8), nullable=True), schema=SCHEMA)


def downgrade() -> None:
    op.drop_column("animals", "purpose", schema=SCHEMA)
    for col in ("min_adg_kg_day", "target_sale_weight_kg", "beef_enabled", "milk_enabled"):
        op.drop_column("tenant_configs", col, schema=SCHEMA)
