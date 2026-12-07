from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from src.domain.models.health_record import (
    HealthRecord,
    compute_withdrawal_until,
    is_in_withdrawal,
)
from src.infrastructure.db.orm.health_record import HealthRecordORM
from src.infrastructure.repos.animals_sqlalchemy import AnimalsSQLAlchemyRepository
from src.infrastructure.repos.health_records_sqlalchemy import HealthRecordsSQLAlchemyRepository
from src.utils.datetime_tz import local_today
from tests.unit.db_helpers import make_animal, sqlite_session

# 15:00 UTC is 10:00 in Ecuador, the same calendar day.
OCCURRED = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)


def test_withdrawal_adds_duration_and_withdrawal_days():
    assert compute_withdrawal_until(OCCURRED, 3, 4) == date(2026, 12, 8)


def test_withdrawal_without_duration_counts_from_the_event_day():
    assert compute_withdrawal_until(OCCURRED, None, 5) == date(2026, 12, 6)


@pytest.mark.parametrize("days", [None, 0])
def test_no_withdrawal_days_means_no_withdrawal(days):
    assert compute_withdrawal_until(OCCURRED, 3, days) is None


def test_withdrawal_uses_the_ecuador_day_of_the_event():
    # 02:00 UTC on the 2nd is still the 1st in Ecuador (UTC-5).
    late_evening = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)
    assert compute_withdrawal_until(late_evening, None, 1) == date(2026, 12, 2)


def test_is_in_withdrawal_window_is_inclusive():
    until = date(2026, 12, 5)
    assert not is_in_withdrawal(date(2026, 11, 30), OCCURRED, until)
    assert is_in_withdrawal(date(2026, 12, 1), OCCURRED, until)
    assert is_in_withdrawal(date(2026, 12, 5), OCCURRED, until)
    assert not is_in_withdrawal(date(2026, 12, 6), OCCURRED, until)
    assert not is_in_withdrawal(date(2026, 12, 1), OCCURRED, None)


def test_recompute_follows_the_record_fields():
    record = HealthRecord.create(
        tenant_id=uuid4(),
        animal_id=uuid4(),
        event_type="TREATMENT",
        occurred_at=OCCURRED,
        duration_days=2,
        withdrawal_days=3,
    )
    record.recompute_withdrawal()
    assert record.withdrawal_until == date(2026, 12, 6)
    record.withdrawal_days = None
    record.recompute_withdrawal()
    assert record.withdrawal_until is None


def _record(tenant_id, animal_id, occurred_at, until, *, deleted=False):
    return HealthRecordORM(
        id=uuid4(),
        tenant_id=tenant_id,
        animal_id=animal_id,
        event_type="TREATMENT",
        occurred_at=occurred_at,
        withdrawal_days=1,
        withdrawal_until=until,
        deleted_at=datetime.now(UTC) if deleted else None,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        version=1,
    )


async def test_live_withdrawal_queries_and_animal_filter():
    tenant_id = uuid4()
    today = local_today()
    noon_today = datetime.combine(today, datetime.min.time(), tzinfo=UTC) + timedelta(hours=17)
    async with sqlite_session() as session:
        treated = make_animal(tenant_id, "T1")
        expired = make_animal(tenant_id, "T2")
        future = make_animal(tenant_id, "T3")
        deleted = make_animal(tenant_id, "T4")
        clean = make_animal(tenant_id, "T5")
        session.add_all([treated, expired, future, deleted, clean])
        await session.flush()
        session.add_all(
            [
                _record(tenant_id, treated.id, noon_today - timedelta(days=2), today),
                _record(
                    tenant_id,
                    expired.id,
                    noon_today - timedelta(days=5),
                    today - timedelta(days=1),
                ),
                # Registered ahead of time: not in withdrawal yet.
                _record(
                    tenant_id,
                    future.id,
                    noon_today + timedelta(days=2),
                    today + timedelta(days=5),
                ),
                _record(
                    tenant_id,
                    deleted.id,
                    noon_today - timedelta(days=1),
                    today + timedelta(days=3),
                    deleted=True,
                ),
            ]
        )
        await session.flush()

        health = HealthRecordsSQLAlchemyRepository(session)
        assert await health.withdrawals_by_animal(tenant_id) == {treated.id: today}
        assert await health.withdrawals_by_animal(tenant_id, today + timedelta(days=3)) == {
            future.id: today + timedelta(days=5)
        }

        animals = AnimalsSQLAlchemyRepository(session)
        in_w = await animals.list(tenant_id, in_milk_withdrawal=True)
        assert [a.tag for a in in_w] == ["T1"]
        out_w = await animals.list(tenant_id, in_milk_withdrawal=False)
        assert [a.tag for a in out_w] == ["T2", "T3", "T4", "T5"]
        assert await animals.count(tenant_id, in_milk_withdrawal=True) == 1
