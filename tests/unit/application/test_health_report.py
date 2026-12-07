from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from src.domain.models.health_record import HealthRecord
from src.domain.models.udder_test import UdderTest
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.infrastructure.reports.health_report import build_health_report_data
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()
D = date(2026, 12, 1)


def at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 15, tzinfo=UTC)


async def test_health_report_data(tmp_path):
    async with sqlite_session_factory(tmp_path / "rep.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            cow = make_animal(TENANT, "V-1", name="Lola")
            deleted = make_animal(TENANT, "V-X")
            deleted.deleted_at = at(D)
            uow.session.add_all([cow, deleted])
            await uow.session.flush()
            # Deleted animal: in neither the list nor the totals.
            await uow.health_records.add(
                HealthRecord.create(
                    tenant_id=TENANT,
                    animal_id=deleted.id,
                    event_type="TREATMENT",
                    occurred_at=at(D - timedelta(days=2)),
                    cost=Decimal("100"),
                )
            )
            for etype, day, cost, wd in [
                ("TREATMENT", D - timedelta(days=1), "12.5", 5),
                ("VACCINATION", D - timedelta(days=20), "3", None),
                ("VACCINATION", D - timedelta(days=90), "3", None),  # out of range
            ]:
                r = HealthRecord.create(
                    tenant_id=TENANT,
                    animal_id=cow.id,
                    event_type=etype,
                    occurred_at=at(day),
                    cost=Decimal(cost),
                    medication="Oxi" if etype == "TREATMENT" else None,
                    withdrawal_days=wd,
                )
                r.recompute_withdrawal()
                await uow.health_records.add(r)
            await uow.udder_tests.add(UdderTest.create(TENANT, cow.id, D, quarters={"PI": "3"}))
            await uow.commit()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            data = await build_health_report_data(uow, TENANT, D - timedelta(days=30), D, None)
        by_type = {t["event_type"]: (t["count"], t["cost"]) for t in data["by_type"]}
        assert by_type["TREATMENT"] == (1, Decimal("12.5"))
        assert by_type["VACCINATION"] == (1, Decimal("3"))
        assert data["total_events"] == 2 == len(data["events"])
        assert data["total_cost"] == Decimal("15.5")
        assert [(w["animal"], w["until"]) for w in data["active_withdrawals"]] == [
            ("V-1 Lola", D + timedelta(days=4))
        ]
        assert data["udder_summary"]["INFECTADA"] == 1
        assert data["udder_alerts"][0]["positive_quarters"] == ["PI"]
