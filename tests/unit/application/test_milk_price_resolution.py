from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from src.application.services.milk_pricing import resolve_milk_price
from src.domain.models.tenant_config import TenantConfig
from src.infrastructure.db.orm.milk_price import MilkPriceDailyORM
from src.infrastructure.repos.milk_prices_sqlalchemy import MilkPricesSQLAlchemyRepository
from tests.unit.db_helpers import sqlite_session

TENANT = uuid4()
BUYER = uuid4()
OTHER_BUYER = uuid4()


def _price(day: date, value: str, buyer=None, *, deleted=False) -> MilkPriceDailyORM:
    now = datetime.now(UTC)
    return MilkPriceDailyORM(
        id=uuid4(),
        tenant_id=TENANT,
        date=day,
        price_per_l=Decimal(value),
        currency="USD",
        buyer_id=buyer,
        deleted_at=now if deleted else None,
        created_at=now,
        updated_at=now,
        version=1,
    )


async def _resolve(rows, on_date, buyer_id, cfg=None):
    async with sqlite_session() as session:
        session.add_all(rows)
        await session.flush()
        uow = SimpleNamespace(milk_prices=MilkPricesSQLAlchemyRepository(session))
        return await resolve_milk_price(uow, TENANT, on_date, buyer_id, cfg)


async def test_latest_buyer_price_on_or_before_the_day_wins():
    rows = [
        _price(date(2026, 11, 1), "0.40", BUYER),
        _price(date(2026, 11, 20), "0.45", BUYER),
        _price(date(2026, 12, 15), "0.60", BUYER),  # future: never used
        _price(date(2026, 12, 1), "0.50"),  # general price, more recent
    ]
    resolved = await _resolve(rows, date(2026, 12, 6), BUYER)
    assert resolved.price_per_l == Decimal("0.45")
    assert resolved.source == "buyer"


async def test_a_future_price_is_never_used():
    rows = [_price(date(2026, 12, 15), "0.60", BUYER), _price(date(2026, 12, 20), "0.70")]
    resolved = await _resolve(rows, date(2026, 12, 6), BUYER)
    assert resolved.price_per_l is None
    assert resolved.source == "none"


async def test_general_price_when_the_buyer_has_none():
    rows = [_price(date(2026, 11, 1), "0.41"), _price(date(2026, 11, 1), "0.55", OTHER_BUYER)]
    resolved = await _resolve(rows, date(2026, 12, 6), BUYER)
    assert (resolved.price_per_l, resolved.source) == (Decimal("0.41"), "general")


async def test_tenant_default_before_another_buyers_price():
    cfg = TenantConfig(tenant_id=TENANT, default_price_per_l=Decimal("0.39"))
    rows = [_price(date(2026, 11, 1), "0.55", OTHER_BUYER)]
    resolved = await _resolve(rows, date(2026, 12, 6), BUYER, cfg)
    assert (resolved.price_per_l, resolved.source) == (Decimal("0.39"), "tenant_default")


async def test_any_buyer_price_as_last_resort():
    rows = [_price(date(2026, 11, 1), "0.55", OTHER_BUYER)]
    resolved = await _resolve(rows, date(2026, 12, 6), BUYER)
    assert (resolved.price_per_l, resolved.source) == (Decimal("0.55"), "any_buyer")
    assert resolved.amount_for(Decimal("10.005")) == Decimal("5.50")


async def test_deleted_prices_are_ignored():
    rows = [
        _price(date(2026, 12, 1), "0.90", BUYER, deleted=True),
        _price(date(2026, 11, 1), "0.40", BUYER),
    ]
    resolved = await _resolve(rows, date(2026, 12, 6), BUYER)
    assert resolved.price_per_l == Decimal("0.40")
