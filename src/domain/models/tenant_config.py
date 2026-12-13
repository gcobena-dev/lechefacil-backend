from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID


@dataclass(slots=True)
class TenantConfig:
    tenant_id: UUID
    name: str = "Mi Finca"
    location: str | None = None
    default_buyer_id: UUID | None = None
    default_density: Decimal = Decimal("1.03")
    default_delivery_input_unit: str = "l"
    default_production_input_unit: str = "lb"
    default_currency: str = "USD"
    default_price_per_l: Decimal | None = None
    # A heifer is ready to breed from this age and weight (live, see weights)
    min_breeding_age_months: int = 15
    min_breeding_weight_kg: Decimal = Decimal("350")
    # What the farm produces: menus and the animal page follow these.
    milk_enabled: bool = True
    beef_enabled: bool = False
    # Growing animals: ready to sell from this weight (None = not used), and
    # "not gaining" below this daily gain between the last two weighings.
    target_sale_weight_kg: Decimal | None = None
    min_adg_kg_day: Decimal = Decimal("0.30")
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
