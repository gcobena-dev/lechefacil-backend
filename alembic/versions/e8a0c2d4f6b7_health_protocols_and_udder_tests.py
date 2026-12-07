"""Health protocols, udder tests and health_records.protocol_id

Revision ID: e8a0c2d4f6b7
Revises: d6f8b0c2e4a5
Create Date: 2026-12-06 12:00:00.000000

Additive only. What is due for a protocol and the udder classification of a
cow are computed live from these rows; nothing derived is stored.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "e8a0c2d4f6b7"
down_revision: Union[str, Sequence[str], None] = "d6f8b0c2e4a5"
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
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    ]


def upgrade() -> None:
    op.create_table(
        "health_protocols",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("event_type", sa.String(50), nullable=False),
        sa.Column("product", sa.String(255), nullable=True),
        sa.Column("interval_days", sa.Integer(), nullable=False),
        sa.Column("scope", sa.String(20), nullable=False, server_default="ALL"),
        sa.Column("lot_id", sa.Uuid(), nullable=True),
        sa.Column("min_age_months", sa.Integer(), nullable=True),
        sa.Column("max_age_months", sa.Integer(), nullable=True),
        sa.Column("withdrawal_days", sa.Integer(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("notes", sa.Text(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("interval_days > 0", name="ck_health_protocols_interval"),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_health_protocols_tenant",
        "health_protocols",
        ["tenant_id", "active"],
        schema=SCHEMA,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.add_column(
        "health_records",
        sa.Column("protocol_id", sa.Uuid(), nullable=True),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_health_records_protocol",
        "health_records",
        ["tenant_id", "protocol_id", "animal_id"],
        schema=SCHEMA,
        postgresql_where=sa.text("protocol_id IS NOT NULL AND deleted_at IS NULL"),
    )

    op.create_table(
        "udder_tests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("animal_id", sa.Uuid(), nullable=False),
        sa.Column("tested_on", sa.Date(), nullable=False),
        sa.Column("method", sa.String(10), nullable=False, server_default="CMT"),
        sa.Column("q_ai", sa.String(1), nullable=True),
        sa.Column("q_ad", sa.String(1), nullable=True),
        sa.Column("q_pi", sa.String(1), nullable=True),
        sa.Column("q_pd", sa.String(1), nullable=True),
        sa.Column("scc", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["tenant_id", "animal_id"],
            [f"{SCHEMA}.animals.tenant_id", f"{SCHEMA}.animals.id"],
            name="fk_udder_tests_animal",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "idx_udder_tests_tenant_animal",
        "udder_tests",
        ["tenant_id", "animal_id", "tested_on"],
        schema=SCHEMA,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_udder_tests_tenant_animal", table_name="udder_tests", schema=SCHEMA)
    op.drop_table("udder_tests", schema=SCHEMA)
    op.drop_index("idx_health_records_protocol", table_name="health_records", schema=SCHEMA)
    op.drop_column("health_records", "protocol_id", schema=SCHEMA)
    op.drop_index("idx_health_protocols_tenant", table_name="health_protocols", schema=SCHEMA)
    op.drop_table("health_protocols", schema=SCHEMA)
