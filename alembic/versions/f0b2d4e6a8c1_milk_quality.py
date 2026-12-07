"""Milk quality on deliveries and quality pricing rules on buyers

Revision ID: f0b2d4e6a8c1
Revises: e8a0c2d4f6b7
Create Date: 2026-12-06 18:00:00.000000

Additive only. The price adjustment for quality is computed live from these
values and the buyer's rules; nothing derived is stored.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f0b2d4e6a8c1"
down_revision: Union[str, Sequence[str], None] = "e8a0c2d4f6b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "lechefacil"


def upgrade() -> None:
    op.add_column("milk_deliveries", sa.Column("fat_pct", sa.Numeric(5, 2)), schema=SCHEMA)
    op.add_column("milk_deliveries", sa.Column("protein_pct", sa.Numeric(5, 2)), schema=SCHEMA)
    # thousands of cells (scc) / colony forming units (bacteria) per mL
    op.add_column("milk_deliveries", sa.Column("scc", sa.Integer()), schema=SCHEMA)
    op.add_column("milk_deliveries", sa.Column("bacteria_ufc", sa.Integer()), schema=SCHEMA)
    op.add_column("buyers", sa.Column("quality_rules", sa.JSON(), nullable=True), schema=SCHEMA)


def downgrade() -> None:
    op.drop_column("buyers", "quality_rules", schema=SCHEMA)
    for col in ("bacteria_ufc", "scc", "protein_pct", "fat_pct"):
        op.drop_column("milk_deliveries", col, schema=SCHEMA)
