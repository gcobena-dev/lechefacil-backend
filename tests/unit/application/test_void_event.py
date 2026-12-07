"""Register an event and void it again, on a real (SQLite) unit of work."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from src.application.errors import PermissionDenied, ValidationError
from src.application.use_cases.animals import register_event, void_event
from src.domain.models.insemination import Insemination
from src.domain.models.lactation import Lactation
from src.domain.value_objects.role import Role
from src.infrastructure.db.orm.animal_status import AnimalStatusORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from tests.unit.db_helpers import make_animal, make_production, sqlite_session_factory

TENANT = uuid4()
USER = uuid4()
CODES = ["LACTATING", "DRY", "PREGNANT_DRY", "HEIFER", "PREGNANT_HEIFER", "CALF", "SOLD"]
NOW = datetime.now(UTC).replace(microsecond=0)
DRY_OFF_DAY = (NOW - timedelta(days=60)).date()


@pytest.fixture()
async def farm(tmp_path):
    async with sqlite_session_factory(tmp_path / "void.db") as factory:
        statuses = {code: uuid4() for code in CODES}
        async with factory() as session:
            session.add_all(
                AnimalStatusORM(
                    id=sid,
                    tenant_id=None,
                    code=code,
                    translations={"es": {"name": code}},
                    is_system_default=True,
                )
                for code, sid in statuses.items()
            )
            await session.commit()
        yield factory, statuses


def uow_for(factory) -> SQLAlchemyUnitOfWork:
    return SQLAlchemyUnitOfWork(factory)


async def _register(factory, animal_id, type_, occurred_at, data=None):
    async with uow_for(factory) as uow:
        return await register_event.execute(
            uow,
            TENANT,
            Role.ADMIN,
            USER,
            register_event.RegisterEventInput(
                animal_id=animal_id, type=type_, occurred_at=occurred_at, data=data
            ),
        )


async def _void(factory, animal_id, event_id, role=Role.MANAGER, reason="error de registro"):
    async with uow_for(factory) as uow:
        return await void_event.execute(
            uow,
            TENANT,
            role,
            USER,
            void_event.VoidEventInput(animal_id=animal_id, event_id=event_id, reason=reason),
        )


async def _dry_pregnant_cow(factory, statuses):
    """A cow dried off after her first lactation, with a confirmed service."""
    cow = make_animal(TENANT, "V-1", status_id=statuses["PREGNANT_DRY"])
    async with uow_for(factory) as uow:
        uow.session.add(cow)
        await uow.session.flush()
        first = Lactation.create(TENANT, cow.id, 1, DRY_OFF_DAY - timedelta(days=300))
        first.close(DRY_OFF_DAY)
        await uow.lactations.add(first)
        service = Insemination.create(
            tenant_id=TENANT,
            animal_id=cow.id,
            service_date=NOW - timedelta(days=280),
            method="AI",
        )
        service.confirm_pregnancy(check_date=NOW - timedelta(days=240))
        await uow.inseminations.add(service)
        await uow.commit()
    return cow.id, service.id


async def test_void_calving_removes_lactation_and_calf_and_restores_the_cow(farm):
    factory, statuses = farm
    cow_id, service_id = await _dry_pregnant_cow(factory, statuses)
    calving_at = NOW - timedelta(days=3)

    result = await _register(
        factory, cow_id, "CALVING", calving_at, {"calf": {"tag": "C-1", "sex": "FEMALE"}}
    )
    assert result.calf_created is not None
    async with uow_for(factory) as uow:
        uow.session.add(make_production(TENANT, cow_id, NOW.date(), "10", lactation_id=None))
        await uow.commit()

    out = await _void(factory, cow_id, result.event.id)

    assert {"lactation_removed", "services_restored", "calf_removed", "status_restored"} <= set(
        out.reverted
    )
    assert out.event.voided_at is not None and out.event.void_reason == "error de registro"
    assert out.event.voided_by == USER
    async with uow_for(factory) as uow:
        cow = await uow.animals.get(TENANT, cow_id)
        assert cow.status_id == statuses["PREGNANT_DRY"]
        lactations = await uow.lactations.list_by_animal(TENANT, cow_id)
        assert [(lac.number, lac.status) for lac in lactations] == [(1, "closed")]
        assert await uow.animals.get(TENANT, result.calf_created.id) is None
        service = await uow.inseminations.get(TENANT, service_id)
        assert service.pregnancy_status == "CONFIRMED"
        assert service.calving_event_id is None
        productions = await uow.milk_productions.list(
            TENANT, date_from=None, date_to=None, animal_id=cow_id
        )
        assert [p.lactation_id for p in productions] == [None]
        # The event stays on the timeline, marked.
        events = await uow.animal_events.list_by_animal(TENANT, cow_id)
        assert [e.voided_at is not None for e in events] == [True]


async def test_calving_links_earlier_recorded_milk_and_a_calf_with_records_is_kept(farm):
    factory, statuses = farm
    cow_id, _ = await _dry_pregnant_cow(factory, statuses)
    calving_at = NOW - timedelta(days=5)
    milk_day = (NOW - timedelta(days=2)).date()
    async with uow_for(factory) as uow:
        # Milk recorded before the calving itself was registered.
        uow.session.add(make_production(TENANT, cow_id, milk_day, "8"))
        await uow.commit()

    result = await _register(
        factory, cow_id, "CALVING", calving_at, {"calf": {"tag": "C-2", "sex": "MALE"}}
    )
    async with uow_for(factory) as uow:
        productions = await uow.milk_productions.list(
            TENANT, date_from=None, date_to=None, animal_id=cow_id
        )
        assert [p.lactation_id for p in productions] == [result.lactation_opened.id]
        # Something recorded for the calf: it must survive the void.
        await _register_health(uow, result.calf_created.id)

    out = await _void(factory, cow_id, result.event.id)
    assert out.calf_kept == result.calf_created.id
    async with uow_for(factory) as uow:
        assert await uow.animals.get(TENANT, result.calf_created.id) is not None


async def _register_health(uow, animal_id):
    from src.domain.models.health_record import HealthRecord

    await uow.health_records.add(
        HealthRecord.create(
            tenant_id=TENANT, animal_id=animal_id, event_type="VACCINATION", occurred_at=NOW
        )
    )
    await uow.commit()


async def test_only_the_last_event_can_be_voided(farm):
    factory, statuses = farm
    cow_id, _ = await _dry_pregnant_cow(factory, statuses)
    calving = await _register(factory, cow_id, "CALVING", NOW - timedelta(days=10))
    dry_off = await _register(factory, cow_id, "DRY_OFF", NOW - timedelta(days=1))

    with pytest.raises(ValidationError):
        await _void(factory, cow_id, calving.event.id)

    out = await _void(factory, cow_id, dry_off.event.id)
    assert "lactation_reopened" in out.reverted
    async with uow_for(factory) as uow:
        cow = await uow.animals.get(TENANT, cow_id)
        assert cow.status_id == statuses["LACTATING"]
        assert (await uow.lactations.get_open(TENANT, cow_id)).number == 2

    # With the dry-off voided, the calving is the last event again.
    out = await _void(factory, cow_id, calving.event.id)
    assert "lactation_removed" in out.reverted
    with pytest.raises(ValidationError):
        await _void(factory, cow_id, calving.event.id)  # already voided


async def test_void_sale_reactivates_the_animal(farm):
    factory, statuses = farm
    cow_id, _ = await _dry_pregnant_cow(factory, statuses)
    await _register(factory, cow_id, "CALVING", NOW - timedelta(days=30))
    sale = await _register(factory, cow_id, "SALE", NOW - timedelta(days=1), {"reason": "venta"})
    async with uow_for(factory) as uow:
        sold = await uow.animals.get(TENANT, cow_id)
        assert sold.disposition_at is not None and sold.status_id == statuses["SOLD"]

    out = await _void(factory, cow_id, sale.event.id)
    assert {"reactivated", "lactation_reopened"} <= set(out.reverted)
    async with uow_for(factory) as uow:
        cow = await uow.animals.get(TENANT, cow_id)
        assert cow.disposition_at is None and cow.disposition_reason is None
        assert cow.status_id == statuses["LACTATING"]
        assert await uow.lactations.get_open(TENANT, cow_id) is not None


async def test_dry_off_requires_an_open_lactation(farm):
    factory, statuses = farm
    cow_id, _ = await _dry_pregnant_cow(factory, statuses)
    with pytest.raises(ValidationError):
        await _register(factory, cow_id, "DRY_OFF", NOW - timedelta(days=1))


async def test_workers_cannot_void(farm):
    factory, statuses = farm
    cow_id, _ = await _dry_pregnant_cow(factory, statuses)
    calving = await _register(factory, cow_id, "CALVING", NOW - timedelta(days=1))
    with pytest.raises(PermissionDenied):
        await _void(factory, cow_id, calving.event.id, role=Role.WORKER)


def test_void_locks_the_event_row():
    from sqlalchemy.dialects import postgresql

    from src.infrastructure.repos.animal_events_sqlalchemy import (
        AnimalEventsSQLAlchemyRepository,
    )

    stmt = AnimalEventsSQLAlchemyRepository.get_statement(uuid4(), uuid4(), for_update=True)
    assert "FOR UPDATE" in str(stmt.compile(dialect=postgresql.dialect()))
    plain = AnimalEventsSQLAlchemyRepository.get_statement(uuid4(), uuid4())
    assert "FOR UPDATE" not in str(plain.compile(dialect=postgresql.dialect()))


async def test_void_reads_the_event_with_a_lock(farm, monkeypatch):
    factory, statuses = farm
    cow_id, _ = await _dry_pregnant_cow(factory, statuses)
    calving = await _register(factory, cow_id, "CALVING", NOW - timedelta(days=10))
    from src.infrastructure.repos.animal_events_sqlalchemy import (
        AnimalEventsSQLAlchemyRepository,
    )

    calls = []
    original = AnimalEventsSQLAlchemyRepository.get

    async def spy(self, tenant_id, event_id, *, for_update=False):
        calls.append(for_update)
        return await original(self, tenant_id, event_id, for_update=for_update)

    monkeypatch.setattr(AnimalEventsSQLAlchemyRepository, "get", spy)
    await _void(factory, cow_id, calving.event.id)
    assert calls[0] is True
