"""Reference price of live cattle, by category, from a date on.

Used to value the herd (services/beef.py): an animal is worth its last weight
x the price per kg of its category, else the price per head. The price of a
day is the latest one dated on or before it. `category` None applies to every
category without a price of its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

PRICE_CATEGORIES = ("TERNERO", "TERNERA", "TORETE", "NOVILLO", "TORO", "VACONA", "VACA")


@dataclass(slots=True)
class LivestockPrice:
    id: UUID
    tenant_id: UUID
    date: date
    category: str | None = None
    price_per_kg: Decimal | None = None
    price_per_head: Decimal | None = None
    notes: str | None = None
    recorded_by: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @classmethod
    def create(cls, tenant_id: UUID, day: date, **kw) -> LivestockPrice:
        return cls(id=uuid4(), tenant_id=tenant_id, date=day, **kw)
