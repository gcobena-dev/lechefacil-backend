"""Animal weights and breeding-readiness settings of the farm

Revision ID: f2d4f6b8c0e3
Revises: f1c3e5a7b9d2
Create Date: 2026-12-06 20:00:00.000000

Additive only. Daily gain and "ready to breed" are computed live.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f2d4f6b8c0e3"
down_revision: Union[str, Sequence[str], None] = "f1c3e5a7b9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "lechefacil"


def upgrade() -> None:
    op.create_table(
        "animal_weights",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("animal_id", sa.Uuid(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("weight_kg", sa.Numeric(7, 2), nullable=False),
        sa.Column("method", sa.String(12), nullable=False, server_default="BALANZA"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("weight_kg > 0", name="ck_animal_weights_weight"),
        sa.CheckConstraint(
            "method IN ('BALANZA', 'CINTA', 'ESTIMADO')", name="ck_animal_weights_method"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "animal_id"],
            [f"{SCHEMA}.animals.tenant_id", f"{SCHEMA}.animals.id"],
            name="fk_animal_weights_animal",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_animal_weights_tenant_animal",
        "animal_weights",
        ["tenant_id", "animal_id", "date"],
        schema=SCHEMA,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.add_column(
        "tenant_configs",
        sa.Column(
            "min_breeding_age_months", sa.Integer(), nullable=False, server_default="15"
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "tenant_configs",
        sa.Column(
            "min_breeding_weight_kg", sa.Numeric(6, 1), nullable=False, server_default="350"
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("tenant_configs", "min_breeding_weight_kg", schema=SCHEMA)
    op.drop_column("tenant_configs", "min_breeding_age_months", schema=SCHEMA)
    op.drop_index("idx_animal_weights_tenant_animal", table_name="animal_weights", schema=SCHEMA)
    op.drop_table("animal_weights", schema=SCHEMA)
