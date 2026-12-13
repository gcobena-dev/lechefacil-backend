"""Buyers: the default buyer can't be deactivated; delivery edits validate the buyer."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from src.application.errors import NotFound, ValidationError
from src.domain.models.buyer import Buyer
from src.domain.models.milk_delivery import MilkDelivery
from src.domain.models.tenant_config import TenantConfig
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers.buyers import list_buyers, update_buyer
from src.interfaces.http.routers.milk_deliveries import update_delivery
from src.interfaces.http.schemas.buyers import BuyerUpdate
from src.interfaces.http.schemas.milk_deliveries import MilkDeliveryUpdate
from tests.unit.db_helpers import sqlite_session_factory

TENANT = uuid4()


def _ctx(tenant=TENANT) -> AuthContext:
    return AuthContext(
        user_id=uuid4(), email="a@x", tenant_id=tenant, role=Role.ADMIN, memberships=[], claims={}
    )


@pytest.fixture()
async def farm(tmp_path):
    async with sqlite_session_factory(tmp_path / "buyers.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            default = await uow.buyers.add(Buyer.create(tenant_id=TENANT, name="Nestlé"))
            other = await uow.buyers.add(Buyer.create(tenant_id=TENANT, name="Quesera"))
            inactive = await uow.buyers.add(
                Buyer.create(tenant_id=TENANT, name="Viejo", is_active=False)
            )
            foreign = await uow.buyers.add(Buyer.create(tenant_id=uuid4(), name="Ajeno"))
            await uow.tenant_config.upsert(
                TenantConfig(
                    tenant_id=TENANT,
                    default_buyer_id=default.id,
                    default_price_per_l=Decimal("0.50"),
                )
            )
            delivery = await uow.milk_deliveries.add(
                MilkDelivery.create(
                    tenant_id=TENANT,
                    buyer_id=default.id,
                    date_time=datetime(2026, 12, 5, 15, tzinfo=UTC),
                    volume_l=Decimal("100"),
                    price_snapshot=Decimal("0.50"),
                    currency="USD",
                    amount=Decimal("50"),
                )
            )
            await uow.commit()
        yield factory, default, other, inactive, foreign, delivery


async def test_default_buyer_cannot_be_deactivated(farm):
    factory, default, other, *_ = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(ValidationError) as exc:
            await update_buyer(default.id, BuyerUpdate(is_active=False), _ctx(), uow)
        assert exc.value.details == {"reason": "default_buyer"}
        assert "predeterminado" in exc.value.message
        # Renaming it is fine, and any other buyer can be deactivated.
        renamed = await update_buyer(default.id, BuyerUpdate(name="Nestlé SA"), _ctx(), uow)
        assert renamed.name == "Nestlé SA" and renamed.is_active
        off = await update_buyer(other.id, BuyerUpdate(is_active=False), _ctx(), uow)
        assert off.is_active is False


async def test_delivery_update_validates_the_new_buyer(farm):
    factory, default, other, inactive, foreign, delivery = farm
    did = str(delivery.id)
    async with SQLAlchemyUnitOfWork(factory) as uow:
        with pytest.raises(ValidationError):
            await update_delivery(
                did, MilkDeliveryUpdate(version=1, buyer_id=inactive.id), _ctx(), uow
            )
        with pytest.raises(NotFound):
            await update_delivery(
                did, MilkDeliveryUpdate(version=1, buyer_id=foreign.id), _ctx(), uow
            )
        moved = await update_delivery(
            did, MilkDeliveryUpdate(version=1, buyer_id=other.id), _ctx(), uow
        )
        assert moved.buyer_id == other.id


async def test_delivery_update_keeps_its_buyer_even_if_deactivated_later(farm):
    factory, default, other, inactive, foreign, delivery = farm
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await uow.buyers.update(TENANT, default.id, {"is_active": False})
        await uow.commit()
    async with SQLAlchemyUnitOfWork(factory) as uow:
        out = await update_delivery(
            str(delivery.id),
            MilkDeliveryUpdate(version=1, buyer_id=default.id, volume_l=Decimal("80")),
            _ctx(),
            uow,
        )
        assert out.volume_l == Decimal("80")


@pytest.mark.parametrize(
    ("params", "names"),
    [
        ({}, ["Nestlé", "Quesera", "Viejo"]),
        ({"active_only": True}, ["Nestlé", "Quesera"]),
        ({"active_only": False}, ["Nestlé", "Quesera", "Viejo"]),
        ({"include_inactive": False}, ["Nestlé", "Quesera"]),
        ({"include_inactive": True}, ["Nestlé", "Quesera", "Viejo"]),
    ],
)
async def test_list_buyers_lists_all_by_default(farm, params, names):
    factory, *_ = farm
    kwargs = {"active_only": None, "include_inactive": None, "role": None, **params}
    async with SQLAlchemyUnitOfWork(factory) as uow:
        out = await list_buyers(**kwargs, context=_ctx(), uow=uow)
    assert [b.name for b in out] == names
