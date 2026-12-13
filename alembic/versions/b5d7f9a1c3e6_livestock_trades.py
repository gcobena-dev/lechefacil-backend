"""Compras y ventas de animales, roles de los contactos y retiro de carne

Revision ID: b5d7f9a1c3e6
Revises: a4c6e8f0b2d5
Create Date: 2026-12-11 12:00:00.000000

Additive only:
- buyers.roles: what a contact is to the farm (MILK buyer, LIVESTOCK buyer,
  SUPPLIER of animals). Existing buyers are milk buyers.
- health_records / health_protocols.meat_withdrawal_days: days before the
  animal can go to slaughter after a treatment (computed live, never stored).
- livestock_trades + livestock_trade_animals: one purchase or sale of one or
  more animals. Each animal's amount is computed live from the trade.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b5d7f9a1c3e6"
down_revision: str | Sequence[str] | None = "a4c6e8f0b2d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "lechefacil"


def upgrade() -> None:
    op.add_column(
        "buyers",
        sa.Column("roles", sa.JSON(), nullable=False, server_default=sa.text("'[\"MILK\"]'")),
        schema=SCHEMA,
    )
    for table in ("health_records", "health_protocols"):
        op.add_column(
            table, sa.Column("meat_withdrawal_days", sa.Integer(), nullable=True), schema=SCHEMA
        )

    op.create_table(
        "livestock_trades",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("contact_id", sa.Uuid(), nullable=True),
        sa.Column("pricing", sa.String(10), nullable=False),
        sa.Column("price_per_kg", sa.Numeric(10, 4), nullable=True),
        sa.Column("price_per_head", sa.Numeric(12, 2), nullable=True),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("transport_cost", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("commission_cost", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("other_costs", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("channel", sa.String(16), nullable=True),
        sa.Column("weight_method", sa.String(10), nullable=False, server_default="BALANZA"),
        sa.Column("guide_number", sa.String(64), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.Column("voided_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("kind IN ('PURCHASE', 'SALE')", name="ck_livestock_trades_kind"),
        sa.CheckConstraint(
            "pricing IN ('PER_KG', 'PER_HEAD', 'TOTAL')", name="ck_livestock_trades_pricing"
        ),
        sa.CheckConstraint(
            "pricing <> 'PER_KG' OR price_per_kg > 0", name="ck_livestock_trades_per_kg"
        ),
        sa.CheckConstraint(
            "pricing <> 'PER_HEAD' OR price_per_head > 0", name="ck_livestock_trades_per_head"
        ),
        sa.CheckConstraint(
            "pricing <> 'TOTAL' OR total_amount > 0", name="ck_livestock_trades_total"
        ),
        sa.ForeignKeyConstraint(
            ["contact_id"], [f"{SCHEMA}.buyers.id"], name="fk_livestock_trades_contact"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_livestock_trades_tenant_date",
        "livestock_trades",
        ["tenant_id", "date"],
        schema=SCHEMA,
    )
    op.create_table(
        "livestock_trade_animals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("trade_id", sa.Uuid(), nullable=False),
        sa.Column("animal_id", sa.Uuid(), nullable=False),
        sa.Column("weight_kg", sa.Numeric(8, 2), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("weight_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["trade_id"], [f"{SCHEMA}.livestock_trades.id"], name="fk_trade_animals_trade"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "animal_id"],
            [f"{SCHEMA}.animals.tenant_id", f"{SCHEMA}.animals.id"],
            name="fk_trade_animals_animal",
        ),
        sa.UniqueConstraint("trade_id", "animal_id", name="ux_trade_animals_trade_animal"),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_trade_animals_animal",
        "livestock_trade_animals",
        ["tenant_id", "animal_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("idx_trade_animals_animal", table_name="livestock_trade_animals", schema=SCHEMA)
    op.drop_table("livestock_trade_animals", schema=SCHEMA)
    op.drop_index("idx_livestock_trades_tenant_date", table_name="livestock_trades", schema=SCHEMA)
    op.drop_table("livestock_trades", schema=SCHEMA)
    for table in ("health_protocols", "health_records"):
        op.drop_column(table, "meat_withdrawal_days", schema=SCHEMA)
    op.drop_column("buyers", "roles", schema=SCHEMA)
