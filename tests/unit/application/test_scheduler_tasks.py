from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select

from src.domain.models.insemination import Insemination
from src.infrastructure.db.orm.notification import NotificationORM
from src.infrastructure.db.orm.scheduled_alert_log import ScheduledAlertLogORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.infrastructure.scheduler import reproduction_tasks
from src.interfaces.http.main import _next_run
from src.utils.datetime_tz import DEFAULT_TZ
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()


def test_next_run_is_six_in_the_morning_in_ecuador():
    # 10:00 UTC = 05:00 Ecuador: today at 06:00 Ecuador (11:00 UTC).
    now = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
    assert _next_run(now, 6) == datetime(2026, 12, 6, 6, 0, tzinfo=DEFAULT_TZ)
    assert _next_run(now, 6).astimezone(UTC).hour == 11
    # 12:00 UTC = 07:00 Ecuador: tomorrow.
    later = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    assert _next_run(later, 6) == datetime(2026, 12, 7, 6, 0, tzinfo=DEFAULT_TZ)


async def test_each_pending_check_is_notified_once(tmp_path, monkeypatch):
    async with sqlite_session_factory(tmp_path / "sched.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            cow = make_animal(TENANT, "V-1")
            uow.session.add(cow)
            await uow.session.flush()
            await uow.inseminations.add(
                Insemination.create(
                    tenant_id=TENANT,
                    animal_id=cow.id,
                    service_date=datetime.now(UTC) - timedelta(days=40),
                    method="AI",
                )
            )
            await uow.commit()

        sent = []

        async def fake_notify(session, ntype, fresh, **kwargs):
            sent.append((ntype, {t: list(a) for t, a in fresh.items()}))

        monkeypatch.setattr(reproduction_tasks, "_notify_tenants", fake_notify)
        await reproduction_tasks.run_daily_tasks(None, factory)
        await reproduction_tasks.run_daily_tasks(None, factory)

        assert len(sent) == 1
        assert sent[0][1] == {TENANT: [cow.id]}
        async with factory() as session:
            logged = await session.scalar(select(func.count()).select_from(ScheduledAlertLogORM))
            assert logged == 1
            assert await session.scalar(select(func.count()).select_from(NotificationORM)) == 0
