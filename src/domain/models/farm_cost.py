"""A farm expense (feed, veterinary, labor, other), optionally for one lot."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

COST_CATEGORIES = ("ALIMENTO", "VETERINARIO", "MANO_DE_OBRA", "OTRO")
FEED_CATEGORY = "ALIMENTO"


@dataclass(slots=True)
class FarmCost:
    id: UUID
    tenant_id: UUID
    date: date
    category: str
    amount: Decimal
    lot_id: UUID | None = None
    description: str | None = None
    recorded_by: UUID | None = None
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(cls, tenant_id: UUID, day: date, category: str, amount: Decimal, **kw) -> FarmCost:
        return cls(
            id=uuid4(), tenant_id=tenant_id, date=day, category=category, amount=amount, **kw
        )

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)
