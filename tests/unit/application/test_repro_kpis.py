from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from src.domain.models.insemination import Insemination
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers.dashboard import _compute_repro_kpis_for_range
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()
START = datetime(2026, 1, 1, tzinfo=UTC)


async def test_pregnant_pct_is_per_cow_and_conception_rate_per_service(tmp_path):
    async with sqlite_session_factory(tmp_path / "kpi.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            a, b = make_animal(TENANT, "V-1"), make_animal(TENANT, "V-2")
            uow.session.add_all([a, b])
            await uow.session.flush()
            # Cow a: two failed services, then pregnant. Cow b: one open.
            for animal, days, status in [
                (a, 10, "OPEN"),
                (a, 31, "OPEN"),
                (a, 52, "CONFIRMED"),
                (b, 20, "OPEN"),
            ]:
                ins = Insemination.create(
                    tenant_id=TENANT,
                    animal_id=animal.id,
                    service_date=START + timedelta(days=days),
                    method="AI",
                )
                ins.pregnancy_status = status
                await uow.inseminations.add(ins)
            await uow.commit()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            k = await _compute_repro_kpis_for_range(uow, TENANT, START, START + timedelta(days=100))
        assert k["cows_inseminated"] == 2
        assert k["pregnant_pct"] == 50.0  # 1 of 2 cows
        assert k["open_pct"] == 50.0
        assert k["conception_rate"] == 25.0  # 1 of 4 services
        assert k["_status_counts"] == {"pregnant": 1, "open": 1, "pending": 0, "lost": 0}
