"""Potreraje: grazing contracts (per head or land lease) and the animals out on them

Revision ID: a4c6e8f0b2d5
Revises: f2d4f6b8c0e3
Create Date: 2026-12-08 12:00:00.000000

Additive only. The monthly cost is accrued live from these rows.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "a4c6e8f0b2d5"
down_revision: Union[str, Sequence[str], None] = "f2d4f6b8c0e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "lechefacil"


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "grazing_contracts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("rate_per_head", sa.Numeric(10, 2), nullable=True),
        sa.Column("total_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("kind IN ('PER_HEAD', 'LEASE')", name="ck_grazing_contracts_kind"),
        sa.CheckConstraint(
            "end_date IS NULL OR end_date >= start_date", name="ck_grazing_contracts_dates"
        ),
        sa.CheckConstraint(
            "kind <> 'PER_HEAD' OR rate_per_head > 0", name="ck_grazing_contracts_rate"
        ),
        sa.CheckConstraint(
            "kind <> 'LEASE' OR (total_amount > 0 AND end_date IS NOT NULL)",
            name="ck_grazing_contracts_lease",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_grazing_contracts_tenant",
        "grazing_contracts",
        ["tenant_id", "start_date"],
        schema=SCHEMA,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "grazing_stays",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("animal_id", sa.Uuid(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "end_date IS NULL OR end_date >= start_date", name="ck_grazing_stays_dates"
        ),
        sa.ForeignKeyConstraint(
            ["contract_id"], [f"{SCHEMA}.grazing_contracts.id"], name="fk_grazing_stays_contract"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "animal_id"],
            [f"{SCHEMA}.animals.tenant_id", f"{SCHEMA}.animals.id"],
            name="fk_grazing_stays_animal",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_grazing_stays_contract",
        "grazing_stays",
        ["tenant_id", "contract_id"],
        schema=SCHEMA,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_grazing_stays_contract", table_name="grazing_stays", schema=SCHEMA)
    op.drop_table("grazing_stays", schema=SCHEMA)
    op.drop_index("idx_grazing_contracts_tenant", table_name="grazing_contracts", schema=SCHEMA)
    op.drop_table("grazing_contracts", schema=SCHEMA)
