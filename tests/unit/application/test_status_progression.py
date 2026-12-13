"""El estado avanza con la edad, el destete y la castración."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from src.application.services import status_progression as svc
from src.application.use_cases.animals import register_event, void_event
from src.domain.models.animal_event import AnimalEventType
from src.domain.value_objects.role import Role
from src.infrastructure.db.orm.animal_status import AnimalStatusORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.infrastructure.scheduler.status_tasks import run_status_progression
from src.utils import datetime_tz
from tests.unit.db_helpers import make_animal, sqlite_session_factory

T = uuid4()
USER = uuid4()
DAY = date(2026, 12, 10)
CODES = ("CALF", "HEIFER", "PREGNANT_HEIFER", "YOUNG_BULL", "STEER", "BULL", "LACTATING", "SOLD")


def test_next_status():
    nxt = svc.next_status
    # A calf under 8 months stays a calf, unless it was weaned
    assert nxt("CALF", "FEMALE", date(2026, 6, 1), DAY) is None
    assert nxt("CALF", "FEMALE", date(2026, 6, 1), DAY, weaned=True) == "HEIFER"
    assert nxt("CALF", "FEMALE", date(2026, 3, 1), DAY) == "HEIFER"
    assert nxt("CALF", "FEMALE", date(2026, 3, 1), DAY, pregnant=True) == "PREGNANT_HEIFER"
    assert nxt("CALF", "MALE", date(2026, 3, 1), DAY) == "YOUNG_BULL"
    assert nxt("CALF", "MALE", date(2026, 3, 1), DAY, castrated=True) == "STEER"
    assert nxt("CALF", "MALE", date(2024, 3, 1), DAY) == "BULL"
    assert nxt("YOUNG_BULL", "MALE", date(2025, 6, 1), DAY) is None
    assert nxt("YOUNG_BULL", "MALE", date(2024, 6, 1), DAY) == "BULL"
    assert nxt("YOUNG_BULL", "MALE", date(2025, 6, 1), DAY, castrated=True) == "STEER"
    assert nxt("BULL", "MALE", date(2022, 6, 1), DAY, castrated=True) == "STEER"
    assert nxt("BULL", "MALE", date(2022, 6, 1), DAY) is None
    # Without a birth date only weaning moves a calf; other statuses never move
    assert nxt("CALF", "MALE", None, DAY) is None
    assert nxt("CALF", "MALE", None, DAY, weaned=True) == "YOUNG_BULL"
    assert nxt("CALF", None, date(2026, 1, 1), DAY) is None
    assert nxt("LACTATING", "FEMALE", date(2020, 1, 1), DAY) is None
    assert nxt("HEIFER", "FEMALE", date(2020, 1, 1), DAY) is None


@pytest.fixture()
async def farm(tmp_path, monkeypatch):
    monkeypatch.setattr(datetime_tz, "local_today", lambda: DAY)
    async with sqlite_session_factory(tmp_path / "status.db") as factory:
        statuses = {c: uuid4() for c in CODES}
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


async def _status(factory, animal_id):
    async with SQLAlchemyUnitOfWork(factory) as uow:
        return (await uow.animals.get(T, animal_id)).status_id


async def _event(factory, animal_id, kind, **data):
    async with SQLAlchemyUnitOfWork(factory) as uow:
        return await register_event.execute(
            uow,
            T,
            Role.ADMIN,
            USER,
            register_event.RegisterEventInput(
                animal_id=animal_id,
                type=kind,
                occurred_at=datetime(2026, 12, 1, 15, tzinfo=UTC),
                data=data,
            ),
        )


async def test_weaning_and_castration_move_the_status_and_void_undoes_it(farm):
    factory, st = farm
    heifer = make_animal(T, "F-1", status_id=st["CALF"], birth_date=date(2026, 6, 1))
    bull = make_animal(
        T, "M-1", sex="MALE", status_id=st["YOUNG_BULL"], birth_date=date(2025, 6, 1)
    )
    async with SQLAlchemyUnitOfWork(factory) as uow:
        uow.session.add_all([heifer, bull])
        await uow.commit()

    out = await _event(factory, heifer.id, AnimalEventType.WEANING)
    assert out.new_status_id == st["HEIFER"]
    assert await _status(factory, heifer.id) == st["HEIFER"]

    out = await _event(factory, bull.id, AnimalEventType.CASTRATION)
    assert await _status(factory, bull.id) == st["STEER"]
    async with SQLAlchemyUnitOfWork(factory) as uow:
        await void_event.execute(
            uow, T, Role.ADMIN, USER, void_event.VoidEventInput(bull.id, out.event.id, "error")
        )
    assert await _status(factory, bull.id) == st["YOUNG_BULL"]


async def test_morning_run_moves_only_the_growing_animals_that_are_due(farm):
    factory, st = farm
    animals = {
        "male_10m": make_animal(
            T, "A", sex="MALE", status_id=st["CALF"], birth_date=date(2026, 2, 1)
        ),
        "female_9m": make_animal(T, "B", status_id=st["CALF"], birth_date=date(2026, 3, 1)),
        "young": make_animal(T, "C", sex="MALE", status_id=st["CALF"], birth_date=date(2026, 8, 1)),
        "torete_25m": make_animal(
            T, "D", sex="MALE", status_id=st["YOUNG_BULL"], birth_date=date(2024, 11, 1)
        ),
        "cow": make_animal(T, "E", status_id=st["LACTATING"], birth_date=date(2026, 1, 1)),
        "sold_calf": make_animal(
            T,
            "F",
            status_id=st["CALF"],
            birth_date=date(2026, 1, 1),
            disposition_at=datetime(2026, 11, 1, tzinfo=UTC),
        ),
    }
    async with SQLAlchemyUnitOfWork(factory) as uow:
        uow.session.add_all(animals.values())
        await uow.commit()

    assert await run_status_progression(factory, DAY) == 3
    expected = {
        "male_10m": "YOUNG_BULL",
        "female_9m": "HEIFER",
        "young": "CALF",
        "torete_25m": "BULL",
        "cow": "LACTATING",
        "sold_calf": "CALF",
    }
    for key, code in expected.items():
        assert await _status(factory, animals[key].id) == st[code], key
    # Nothing left to move
    assert await run_status_progression(factory, DAY) == 0
