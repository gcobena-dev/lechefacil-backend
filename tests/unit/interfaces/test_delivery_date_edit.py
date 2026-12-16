"""Editing a delivery's date: admin only, never in the future, priced for the new
day; and every edit checks the version it was made on."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.errors import ConflictError, PermissionDenied, ValidationError
from src.domain.models.buyer import Buyer
from src.domain.models.milk_delivery import MilkDelivery
from src.domain.models.milk_price import MilkPrice
from src.domain.models.tenant_config import TenantConfig
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers.milk_deliveries import update_delivery
from src.interfaces.http.schemas.milk_deliveries import MilkDeliveryUpdate
from src.utils.datetime_tz import local_today
from tests.unit.db_helpers import sqlite_session_factory

TENANT = uuid4()


def _ctx(role: Role = Role.ADMIN) -> AuthContext:
    return AuthContext(
        user_id=uuid4(), email="a@x", tenant_id=TENANT, role=role, memberships=[], claims={}
    )


@pytest.fixture()
async def farm(tmp_path):
    async with sqlite_session_factory(tmp_path / "deliveries.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            buyer = await uow.buyers.add(Buyer.create(tenant_id=TENANT, name="Nestlé"))
            await uow.tenant_config.upsert(
                TenantConfig(
                    tenant_id=TENANT,
                    default_buyer_id=buyer.id,
                    default_price_per_l=Decimal("0.50"),
                )
            )
            # The buyer's price went from 0.40 to 0.45 on Dec 10.
            for day, price in ((date(2026, 11, 1), "0.40"), (date(2026, 12, 10), "0.45")):
                await uow.milk_prices.add(
                    MilkPrice.create(
                        tenant_id=TENANT,
                        date=day,
                        price_per_l=Decimal(price),
                        currency="USD",
                        buyer_id=buyer.id,
                    )
                )
            delivery = await uow.milk_deliveries.add(
                MilkDelivery.create(
                    tenant_id=TENANT,
                    buyer_id=buyer.id,
                    date_time=datetime(2026, 12, 12, 15, tzinfo=UTC),  # 10:00 in Ecuador
                    volume_l=Decimal("100"),
                    price_snapshot=Decimal("0.45"),
                    currency="USD",
                    amount=Decimal("45"),
                )
            )
            await uow.commit()
        yield factory, delivery


async def test_admin_moves_the_delivery_and_it_takes_that_days_price(farm):
    factory, delivery = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        out = await update_delivery(
            str(delivery.id),
            MilkDeliveryUpdate(version=1, date_time=datetime(2026, 12, 8, 15, tzinfo=UTC)),
            _ctx(),
            uow,
        )
    assert out.date == date(2026, 12, 8)
    assert out.price_snapshot == Decimal("0.40")
    assert out.amount == Decimal("40.00")
    assert out.version == 2


async def test_manager_cannot_change_the_date_but_can_edit_the_rest(farm):
    factory, delivery = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(PermissionDenied):
            await update_delivery(
                str(delivery.id),
                MilkDeliveryUpdate(version=1, date_time=datetime(2026, 12, 8, 15, tzinfo=UTC)),
                _ctx(Role.MANAGER),
                uow,
            )
        # Sending the same date back (a full form) is not a date change.
        out = await update_delivery(
            str(delivery.id),
            MilkDeliveryUpdate(
                version=1,
                date_time=delivery.date_time,
                volume_l=Decimal("90"),
            ),
            _ctx(Role.MANAGER),
            uow,
        )
    assert out.date == date(2026, 12, 12)
    assert out.volume_l == Decimal("90")


async def test_the_date_cannot_be_in_the_future(farm):
    factory, delivery = farm
    tomorrow = local_today() + timedelta(days=1)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(ValidationError):
            await update_delivery(
                str(delivery.id),
                MilkDeliveryUpdate(
                    version=1,
                    date_time=datetime.combine(tomorrow, datetime.min.time(), UTC)
                    + timedelta(hours=17),
                ),
                _ctx(),
                uow,
            )


async def test_a_stale_version_is_rejected(farm):
    factory, delivery = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await update_delivery(
            str(delivery.id), MilkDeliveryUpdate(version=1, notes="primera"), _ctx(), uow
        )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(ConflictError) as exc:
            await update_delivery(
                str(delivery.id), MilkDeliveryUpdate(version=1, notes="segunda"), _ctx(), uow
            )
    assert exc.value.details["current_version"] == 2
