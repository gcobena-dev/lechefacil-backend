from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from src.domain.models.health_record import HealthRecord
from src.domain.models.lactation import Lactation
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.infrastructure.scheduler import today_tasks
from src.interfaces.http.main import _next_slot
from src.utils.datetime_tz import DEFAULT_TZ, local_today
from tests.unit.db_helpers import make_animal, make_production, sqlite_session_factory

TENANT = uuid4()


def test_next_slot_is_six_or_twenty_ecuador():
    morning = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)  # 05:00 EC
    assert _next_slot(morning) == (datetime(2026, 12, 6, 6, 0, tzinfo=DEFAULT_TZ), 6)
    noon = datetime(2026, 12, 6, 17, 0, tzinfo=UTC)  # 12:00 EC
    assert _next_slot(noon) == (datetime(2026, 12, 6, 20, 0, tzinfo=DEFAULT_TZ), 20)


async def test_morning_and_evening_alerts_are_sent_once(tmp_path, monkeypatch):
    today = local_today()
    async with sqlite_session_factory(tmp_path / "sched.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            cow = make_animal(TENANT, "V-1")
            uow.session.add(cow)
            await uow.session.flush()
            # Open for 70 days (> 60): open_too_long.
            await uow.lactations.add(
                Lactation.create(TENANT, cow.id, 1, today - timedelta(days=70))
            )
            # Withdrawal ends today.
            r = HealthRecord.create(
                tenant_id=TENANT,
                animal_id=cow.id,
                event_type="TREATMENT",
                occurred_at=datetime.now(UTC) - timedelta(days=2),
                medication="Oxi",
                withdrawal_days=2,
            )
            r.recompute_withdrawal()
            await uow.health_records.add(r)
            uow.session.add(make_production(TENANT, cow.id, today - timedelta(days=1), "9"))
            await uow.commit()

        sent = []

        async def fake_send(session, tenant_id, ntype, data):
            sent.append((ntype, data))

        monkeypatch.setattr(today_tasks, "_send", fake_send)
        assert await today_tasks.run_morning_alerts(factory) == 2
        assert await today_tasks.run_morning_alerts(factory) == 0
        types = {t: d for t, d in sent}
        assert set(types) == {"withdrawal_ending", "open_too_long"}
        assert types["open_too_long"]["animal_ids"] == [str(cow.id)]
        assert types["open_too_long"]["route"] == f"/animals/{cow.id}"
        assert types["withdrawal_ending"]["section"] == "withdrawals"

        sent.clear()
        evening = datetime.combine(today, datetime.min.time(), tzinfo=DEFAULT_TZ) + timedelta(
            hours=20, minutes=1
        )
        assert await today_tasks.run_evening_alerts(factory, now=evening) == 1
        assert await today_tasks.run_evening_alerts(factory, now=evening) == 0
        ((ntype, data),) = sent
        assert ntype == "milking_not_recorded"
        assert data["shift"] == "AM"
        assert data["route"] == "/milk/collect"
        assert data["animal_ids"] == [str(cow.id)]
