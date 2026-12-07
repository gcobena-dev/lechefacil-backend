"""GET /health-records loads the animals of the page in one query."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from src.domain.models.health_record import HealthRecord
from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers.health_records import list_herd_health_records_endpoint
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()


async def test_list_uses_one_lookup_for_all_animals(tmp_path):
    async with sqlite_session_factory(tmp_path / "hr.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            cows = [make_animal(TENANT, f"V-{i}", name=f"Vaca {i}") for i in range(3)]
            uow.session.add_all(cows)
            await uow.session.flush()
            for cow in cows:
                await uow.health_records.add(
                    HealthRecord.create(
                        tenant_id=TENANT,
                        animal_id=cow.id,
                        event_type="VET_OBSERVATION",
                        occurred_at=datetime(2026, 12, 1, 15, tzinfo=UTC),
                    )
                )
            await uow.commit()

        async with SQLAlchemyUnitOfWork(factory) as uow:

            async def no_single_lookups(*_a, **_k):
                raise AssertionError("animals.get called per animal (N+1)")

            uow.animals.get = no_single_lookups
            ctx = AuthContext(
                user_id=uuid4(),
                email="a@x",
                tenant_id=TENANT,
                role=Role.ADMIN,
                memberships=[],
                claims={},
            )
            out = await list_herd_health_records_endpoint(
                date_from=None,
                date_to=None,
                event_type=None,
                animal_id=None,
                in_withdrawal=False,
                limit=100,
                offset=0,
                format="json",
                context=ctx,
                uow=uow,
            )
    assert out["total"] == 3
    assert sorted(i.animal.tag for i in out["items"]) == ["V-0", "V-1", "V-2"]
