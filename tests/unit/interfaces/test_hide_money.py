"""Only admins get the farm's prices and amounts, in answers and notifications."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.application.events import dispatcher
from src.application.events.models import (
    AnimalEventCreatedEvent,
    DeliveryRecordedEvent,
    ProductionBulkRecordedEvent,
)
from src.domain.value_objects.role import Role
from src.interfaces.http.money import hide_event_price, hide_health_cost, hide_money
from src.interfaces.http.schemas.milk_deliveries import DeliverySummaryItem, ReconciliationTotals

A, M, W, V = Role.ADMIN, Role.MANAGER, Role.WORKER, Role.VETERINARIAN


@pytest.mark.parametrize("role", list(Role))
def test_amounts_only_for_admins(role):
    item = DeliverySummaryItem(period="2026-12", total_liters=10, total_amount=5)
    hide_money(item, role)
    assert item.total_liters == 10
    assert item.total_amount == (5 if role is A else None)

    zero = Decimal("0")
    totals = ReconciliationTotals(
        produced=10,
        discarded_withdrawal=zero,
        sellable=10,
        delivered=10,
        difference=zero,
        delivered_amount=5,
        delivered_amount_with_quality=5,
    )
    hide_money(totals, role)
    assert totals.produced == 10
    assert totals.delivered_amount == (5 if role is A else None)


@pytest.mark.parametrize("role", list(Role))
def test_sale_price_and_health_cost(role):
    event = hide_event_price(SimpleNamespace(data={"buyer": "X", "price": 900}), role)
    assert event.data["buyer"] == "X"
    assert ("price" in event.data) == (role is A)
    record = hide_health_cost(SimpleNamespace(cost=12), role)
    assert record.cost == (None if role is W else 12)


async def _notified(event, handler) -> dict[Role, str]:
    """The message each role gets for an event recorded by somebody else."""
    members = {uuid4(): role for role in Role}

    class Users:
        async def get(self, _id):
            return None

        async def list_by_tenant(self, _tenant, page, limit):
            rows = [SimpleNamespace(user=SimpleNamespace(id=i), role=r) for i, r in members.items()]
            return rows, len(rows)

    class Buyers:
        async def get(self, *_):
            return SimpleNamespace(name="Quesera")

    sent: dict[Role, str] = {}

    class Service:
        async def send_notification(self, *, user_id, message, data, **_):
            assert members[user_id] not in sent
            sent[members[user_id]] = f"{message} {data}"

    await handler(SimpleNamespace(users=Users(), buyers=Buyers()), Service(), event)
    return sent


async def test_delivery_notification():
    sent = await _notified(
        DeliveryRecordedEvent(
            tenant_id=uuid4(),
            actor_user_id=uuid4(),
            delivery_id=uuid4(),
            buyer_id=uuid4(),
            volume_l=Decimal("80"),
            amount=Decimal("41.77"),
            currency="USD",
            date_time=datetime.now(UTC),
        ),
        dispatcher._handle_delivery_recorded,
    )
    assert set(sent) == {A, M, W}
    assert "41.77" in sent[A]
    assert "41.77" not in sent[M] + sent[W]


async def test_milking_notification_skips_the_vet():
    sent = await _notified(
        ProductionBulkRecordedEvent(
            tenant_id=uuid4(),
            actor_user_id=uuid4(),
            count=3,
            total_volume_l="30",
            shift="AM",
            date_time=datetime.now(UTC),
        ),
        dispatcher._handle_production_bulk_recorded,
    )
    assert set(sent) == {A, M, W}


async def test_sale_notification_price():
    sent = await _notified(
        AnimalEventCreatedEvent(
            tenant_id=uuid4(),
            actor_user_id=uuid4(),
            animal_id=uuid4(),
            event_id=uuid4(),
            event_type="SALE",
            occurred_at=date(2026, 12, 1).isoformat(),
            tag="001",
            name="Vaca",
            event_data={"price": 987.65, "buyer": "Feria"},
        ),
        dispatcher._handle_animal_event_created,
    )
    assert set(sent) == set(Role)
    assert "987.65" in sent[A]
    assert all("Feria" in m for m in sent.values())
    assert all("987.65" not in m for r, m in sent.items() if r is not A)
