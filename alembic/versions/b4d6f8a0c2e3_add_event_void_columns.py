"""Let animal events be voided

Revision ID: b4d6f8a0c2e3
Revises: a3c5e7f9b1d2
Create Date: 2026-12-06 00:00:02.000000

- voided_at / void_reason / voided_by: an annulled event stays on the
  timeline, marked, and every rule that reads events ignores it.
- effects: what registering the event changed (previous status, lactations
  opened/closed, calf created, services settled), written when the event is
  registered so voiding it can put things back exactly. It is the event's own
  audit record, not a copy of state that is read anywhere else.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4d6f8a0c2e3"
down_revision: Union[str, Sequence[str], None] = "a3c5e7f9b1d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "animal_events",
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        schema="lechefacil",
    )
    op.add_column(
        "animal_events",
        sa.Column("void_reason", sa.Text(), nullable=True),
        schema="lechefacil",
    )
    op.add_column(
        "animal_events",
        sa.Column("voided_by", sa.Uuid(as_uuid=True), nullable=True),
        schema="lechefacil",
    )
    op.add_column(
        "animal_events",
        sa.Column("effects", sa.JSON(), nullable=True),
        schema="lechefacil",
    )


def downgrade() -> None:
    for column in ("effects", "voided_by", "void_reason", "voided_at"):
        op.drop_column("animal_events", column, schema="lechefacil")
