from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from src.application.services.health_alerts import collect_health_alerts
from src.domain.models.health_record import HealthRecord
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()
TODAY = date(2026, 12, 6)


def at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 15, tzinfo=UTC)  # 10:00 in Ecuador


async def test_alerts_come_from_the_records_of_active_animals(tmp_path):
    async with sqlite_session_factory(tmp_path / "alerts.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            cow = make_animal(TENANT, "V-1", name="Lola")
            sold = make_animal(TENANT, "V-2", disposition_at=at(TODAY - timedelta(days=1)))
            calf = make_animal(TENANT, "C-1")
            uow.session.add_all([cow, sold, calf])
            await uow.session.flush()
            records = [
                # 3-day treatment with 4 withdrawal days, started 2 days ago.
                HealthRecord.create(
                    tenant_id=TENANT,
                    animal_id=cow.id,
                    event_type="TREATMENT",
                    occurred_at=at(TODAY - timedelta(days=2)),
                    medication="Oxitetraciclina",
                    duration_days=3,
                    withdrawal_days=4,
                ),
                # Sold: no alert even though it is in withdrawal.
                HealthRecord.create(
                    tenant_id=TENANT,
                    animal_id=sold.id,
                    event_type="TREATMENT",
                    occurred_at=at(TODAY - timedelta(days=1)),
                    duration_days=1,
                    withdrawal_days=5,
                ),
                # Due tomorrow.
                HealthRecord.create(
                    tenant_id=TENANT,
                    animal_id=calf.id,
                    event_type="VACCINATION",
                    occurred_at=at(TODAY - timedelta(days=20)),
                    vaccine_name="Aftosa",
                    next_dose_date=TODAY + timedelta(days=1),
                ),
                # Due in 5 days but already given again: no alert.
                HealthRecord.create(
                    tenant_id=TENANT,
                    animal_id=cow.id,
                    event_type="VACCINATION",
                    occurred_at=at(TODAY - timedelta(days=30)),
                    vaccine_name="Brucelosis",
                    next_dose_date=TODAY + timedelta(days=5),
                ),
                HealthRecord.create(
                    tenant_id=TENANT,
                    animal_id=cow.id,
                    event_type="VACCINATION",
                    occurred_at=at(TODAY - timedelta(days=1)),
                    vaccine_name="brucelosis ",
                ),
            ]
            for r in records:
                r.recompute_withdrawal()
                await uow.health_records.add(r)
            await uow.commit()

        async with SQLAlchemyUnitOfWork(factory) as uow:
            alerts = await collect_health_alerts(uow, TENANT, TODAY)

    assert [(a.kind, a.animal.tag, a.priority, a.until) for a in alerts] == [
        ("milk_withdrawal", "V-1", "high", TODAY + timedelta(days=5)),
        ("treatment", "V-1", "medium", TODAY),
        ("vaccination", "C-1", "medium", TODAY + timedelta(days=1)),
    ]
    assert alerts[0].message == "V-1 Lola - Retiro de leche hasta 11/12"
    assert "Oxitetraciclina" in alerts[0].details
