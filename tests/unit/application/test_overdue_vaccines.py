"""Overdue vaccine doses (not given) stay visible in Hoy and the health alerts."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from src.application.services.health_alerts import collect_health_alerts
from src.application.services.today import build_today
from src.domain.models.health_record import HealthRecord
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()
D = date(2026, 12, 6)


def at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 15, tzinfo=UTC)


def vaccine(animal_id, name, *, given_days_ago, due_in):
    return HealthRecord.create(
        tenant_id=TENANT,
        animal_id=animal_id,
        event_type="VACCINATION",
        occurred_at=at(D - timedelta(days=given_days_ago)),
        vaccine_name=name,
        next_dose_date=D + timedelta(days=due_in),
    )


async def _farm(factory):
    async with SQLAlchemyUnitOfWork(factory) as uow:
        late = make_animal(TENANT, "V-1")
        forgotten = make_animal(TENANT, "V-2")
        given = make_animal(TENANT, "V-3")
        uow.session.add_all([late, forgotten, given])
        await uow.session.flush()
        for r in [
            vaccine(late.id, "Aftosa", given_days_ago=40, due_in=-10),
            # More than 60 days overdue: an abandoned reminder.
            vaccine(forgotten.id, "Aftosa", given_days_ago=200, due_in=-70),
            # Overdue but given again afterwards.
            vaccine(given.id, "Rabia", given_days_ago=40, due_in=-10),
            HealthRecord.create(
                tenant_id=TENANT,
                animal_id=given.id,
                event_type="VACCINATION",
                occurred_at=at(D - timedelta(days=5)),
                vaccine_name="rabia",
            ),
        ]:
            await uow.health_records.add(r)
        await uow.commit()


async def test_overdue_dose_is_critical_in_today(tmp_path):
    async with sqlite_session_factory(tmp_path / "v.db") as factory:
        await _farm(factory)
        async with SQLAlchemyUnitOfWork(factory) as uow:
            result = await build_today(uow, TENANT, D, now=at(D))
    items = result.section("protocols_due").items
    assert [(i.tag, i.severity, i.days) for i in items] == [("V-1", "critical", -10)]
    assert "atrasada" in items[0].detail


async def test_overdue_dose_is_a_high_priority_alert(tmp_path):
    async with sqlite_session_factory(tmp_path / "v.db") as factory:
        await _farm(factory)
        async with SQLAlchemyUnitOfWork(factory) as uow:
            alerts = await collect_health_alerts(uow, TENANT, D)
    assert [(a.kind, a.animal.tag, a.priority) for a in alerts] == [("vaccination", "V-1", "high")]
    assert "atrasada" in alerts[0].message
