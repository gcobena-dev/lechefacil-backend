"""Milk price resolution, shared by productions, deliveries and the scale import.

The price of a day is the most recent price registered on that day or before
it, never a future one:

1. the buyer's own price (when there is a buyer);
2. the general price (no buyer);
3. the farm's default price (tenant config);
4. the latest price of any buyer.

`price_snapshot` on productions and deliveries keeps the price that applied when
the row was saved, which is the one denormalized value this app keeps online.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from src.application.interfaces.unit_of_work import UnitOfWork
from src.domain.models.tenant_config import TenantConfig


@dataclass(frozen=True, slots=True)
class ResolvedPrice:
    price_per_l: Decimal | None
    currency: str
    #: buyer | general | tenant_default | any_buyer | none
    source: str

    def amount_for(self, volume_l: Decimal) -> Decimal | None:
        if self.price_per_l is None:
            return None
        return (volume_l * self.price_per_l).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def resolve_milk_price(
    uow: UnitOfWork,
    tenant_id: UUID,
    on_date: date,
    buyer_id: UUID | None,
    cfg: TenantConfig | None = None,
    *,
    default_currency: str = "USD",
) -> ResolvedPrice:
    prices = uow.milk_prices
    if buyer_id is not None:
        p = await prices.get_latest_on_or_before(tenant_id, on_date, buyer_id)
        if p is not None:
            return ResolvedPrice(p.price_per_l, p.currency, "buyer")
    p = await prices.get_latest_on_or_before(tenant_id, on_date, None)
    if p is not None:
        return ResolvedPrice(p.price_per_l, p.currency, "general")
    if cfg is not None and cfg.default_price_per_l is not None:
        return ResolvedPrice(cfg.default_price_per_l, cfg.default_currency, "tenant_default")
    p = await prices.get_latest_on_or_before(tenant_id, on_date, None, any_buyer=True)
    if p is not None:
        return ResolvedPrice(p.price_per_l, p.currency, "any_buyer")
    currency = cfg.default_currency if cfg is not None else default_currency
    return ResolvedPrice(None, currency, "none")


async def get_or_create_tenant_config(uow: UnitOfWork, tenant_id: UUID) -> TenantConfig:
    """The farm's config, created from its most recent price the first time."""
    cfg = await uow.tenant_config.get(tenant_id)
    if cfg:
        return cfg
    most_recent = await uow.milk_prices.get_most_recent(tenant_id)
    cfg = TenantConfig(
        tenant_id=tenant_id,
        default_buyer_id=most_recent.buyer_id if most_recent else None,
        default_price_per_l=most_recent.price_per_l if most_recent else None,
        default_currency=most_recent.currency if most_recent else "USD",
    )
    return await uow.tenant_config.upsert(cfg)
