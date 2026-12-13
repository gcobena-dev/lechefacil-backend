"""A purchase or sale of one or more animals (compras y ventas de ganado).

The money of each animal is not stored: it is computed live from the trade
(see services/livestock_trades.py): weight x price per kg, the price per head,
or the total split by weight. A line keeps its own `amount` only when the user
set a different price for that animal.

A sale gives each animal its SALE event (which takes it out of the herd); a
purchase creates the animals with a PURCHASE event. `event_id` and `weight_id`
on a line are what the trade created, so voiding the trade undoes exactly that.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

TRADE_KINDS = ("PURCHASE", "SALE")
TRADE_PRICINGS = ("PER_KG", "PER_HEAD", "TOTAL")
TRADE_CHANNELS = ("FERIA", "MATADERO", "INTERMEDIARIO", "FINCA", "OTRO")


@dataclass(slots=True)
class LivestockTrade:
    id: UUID
    tenant_id: UUID
    kind: str
    date: date
    pricing: str
    contact_id: UUID | None = None
    price_per_kg: Decimal | None = None
    price_per_head: Decimal | None = None
    total_amount: Decimal | None = None
    transport_cost: Decimal = Decimal("0")
    commission_cost: Decimal = Decimal("0")
    other_costs: Decimal = Decimal("0")
    channel: str | None = None
    weight_method: str = "BALANZA"
    guide_number: str | None = None
    notes: str | None = None
    recorded_by: UUID | None = None
    voided_at: datetime | None = None
    void_reason: str | None = None
    voided_by: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    version: int = 1

    @classmethod
    def create(cls, tenant_id: UUID, kind: str, day: date, pricing: str, **kw) -> LivestockTrade:
        return cls(id=uuid4(), tenant_id=tenant_id, kind=kind, date=day, pricing=pricing, **kw)

    @property
    def is_voided(self) -> bool:
        return self.voided_at is not None

    @property
    def expenses(self) -> Decimal:
        return (
            Decimal(str(self.transport_cost or 0))
            + Decimal(str(self.commission_cost or 0))
            + Decimal(str(self.other_costs or 0))
        )

    def void(self, reason: str, voided_by: UUID | None) -> None:
        self.voided_at = datetime.now(UTC)
        self.void_reason = reason
        self.voided_by = voided_by
        self.bump_version()

    def bump_version(self) -> None:
        self.version += 1
        self.updated_at = datetime.now(UTC)


@dataclass(slots=True)
class LivestockTradeAnimal:
    id: UUID
    tenant_id: UUID
    trade_id: UUID
    animal_id: UUID
    weight_kg: Decimal | None = None
    #: Only when this animal had its own price; otherwise computed live.
    amount: Decimal | None = None
    event_id: UUID | None = None
    weight_id: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @classmethod
    def create(cls, tenant_id: UUID, trade_id: UUID, animal_id: UUID, **kw):
        return cls(id=uuid4(), tenant_id=tenant_id, trade_id=trade_id, animal_id=animal_id, **kw)
