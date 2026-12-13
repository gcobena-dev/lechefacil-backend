"""young bull (Torete) and steer (Novillo) statuses

The status now follows the animal as it grows (services/status_progression):
a male calf becomes a young bull at weaning age, a bull at 24 months, and a
steer once castrated. Two system statuses for the stages that had none.

Revision ID: e2b4d6f8a0c1
Revises: d9f1b3c5e7a9
Create Date: 2026-12-13
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa

from alembic import op

revision: str = "e2b4d6f8a0c1"
down_revision: str | Sequence[str] | None = "d9f1b3c5e7a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = [
    {
        "code": "YOUNG_BULL",
        "translations": {
            "es": {"name": "Torete", "description": "Macho destetado de menos de 24 meses"},
            "en": {"name": "Young bull", "description": "Weaned male under 24 months"},
        },
    },
    {
        "code": "STEER",
        "translations": {
            "es": {"name": "Novillo", "description": "Macho castrado para engorde"},
            "en": {"name": "Steer", "description": "Castrated male raised for meat"},
        },
    },
]


def upgrade() -> None:
    conn = op.get_bind()
    for s in STATUSES:
        exists = conn.execute(
            sa.text(
                "SELECT 1 FROM animal_statuses WHERE code = :code AND tenant_id IS NULL LIMIT 1"
            ),
            {"code": s["code"]},
        ).scalar()
        if exists:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO animal_statuses "
                "(id, tenant_id, code, translations, is_system_default, created_at) "
                "VALUES (:id, NULL, :code, :translations, true, NOW())"
            ),
            {
                "id": _status_id(s["code"]),
                "code": s["code"],
                "translations": json.dumps(s["translations"]),
            },
        )


def _status_id(code: str) -> str:
    """Fixed per code: after a downgrade and upgrade the id is the same, so the
    events that point at it (new_status_id, previous_status_id) still resolve."""
    return str(uuid5(NAMESPACE_URL, f"lechefacil/animal_status/{code}"))


def downgrade() -> None:
    conn = op.get_bind()
    for s in STATUSES:
        # Animals in these statuses go back to the closest old one: BULL
        fallback = "BULL"
        conn.execute(
            sa.text(
                "UPDATE animals SET status_id = (SELECT id FROM animal_statuses "
                "WHERE code = :fallback AND tenant_id IS NULL LIMIT 1) "
                "WHERE status_id IN (SELECT id FROM animal_statuses WHERE code = :code)"
            ),
            {"code": s["code"], "fallback": fallback},
        )
        conn.execute(
            sa.text("DELETE FROM animal_statuses WHERE code = :code AND tenant_id IS NULL"),
            {"code": s["code"]},
        )
