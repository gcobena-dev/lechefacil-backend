"""Bulk milk registration: an invalid animal no longer rejects the whole batch."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import BackgroundTasks

from src.domain.value_objects.role import Role
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers.milk_productions import create_productions_bulk
from src.interfaces.http.schemas.milk_productions import MilkProductionsBulkCreate
from tests.unit.db_helpers import make_animal, make_production, sqlite_session_factory

TENANT = uuid4()
DAY = date(2026, 12, 5)


def _ctx() -> AuthContext:
    return AuthContext(
        user_id=uuid4(), email="w@x", tenant_id=TENANT, role=Role.WORKER, memberships=[], claims={}
    )


async def test_invalid_animals_are_skipped_and_the_rest_created(tmp_path):
    async with sqlite_session_factory(tmp_path / "bulk.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            cow = make_animal(TENANT, "V-1")
            other = make_animal(TENANT, "V-2")
            bull = make_animal(TENANT, "T-1", sex="MALE")
            gone = make_animal(TENANT, "V-3")
            gone.disposition_at = datetime.now(UTC)
            uow.session.add_all([cow, other, bull, gone])
            await uow.session.flush()
            uow.session.add(make_production(TENANT, other.id, DAY, "4"))
            await uow.commit()

        missing = uuid4()
        payload = MilkProductionsBulkCreate(
            date=DAY,
            shift="AM",
            input_unit="l",
            on_conflict="skip",
            items=[
                {"animal_id": cow.id, "input_quantity": "6"},
                {"animal_id": other.id, "input_quantity": "5"},
                {"animal_id": bull.id, "input_quantity": "3"},
                {"animal_id": gone.id, "input_quantity": "3"},
                {"animal_id": missing, "input_quantity": "3"},
            ],
        )
        async with SQLAlchemyUnitOfWork(factory) as uow:
            out = await create_productions_bulk(payload, BackgroundTasks(), None, _ctx(), uow)

        assert [i.animal_id for i in out.items] == [cow.id]
        assert out.items[0].volume_l == Decimal("6")
        reasons = {s.animal_id: s.reason for s in out.skipped}
        assert reasons == {
            other.id: "duplicate",
            bull.id: "invalid_animal",
            gone.id: "invalid_animal",
            missing: "invalid_animal",
        }
        messages = {s.animal_id: s.message for s in out.skipped}
        assert "macho" in messages[bull.id]
        assert "baja" in messages[gone.id]

        async with SQLAlchemyUnitOfWork(factory) as uow:
            saved = await uow.milk_productions.get(TENANT, out.items[0].id)
            assert saved is not None and saved.animal_id == cow.id


async def test_replay_of_a_deleted_row_is_already_applied(tmp_path):
    async with sqlite_session_factory(tmp_path / "bulk.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            cow = make_animal(TENANT, "V-1")
            uow.session.add(cow)
            await uow.session.flush()
            row = make_production(TENANT, cow.id, DAY, "4")
            row.client_request_id = crid = uuid4()
            row.deleted_at = datetime.now(UTC)
            uow.session.add(row)
            await uow.commit()
        payload = MilkProductionsBulkCreate(
            date=DAY,
            on_conflict="skip",
            items=[{"animal_id": cow.id, "input_quantity": "6", "client_request_id": crid}],
        )
        async with SQLAlchemyUnitOfWork(factory) as uow:
            out = await create_productions_bulk(payload, BackgroundTasks(), None, _ctx(), uow)
        assert out.items == []
        assert [s.reason for s in out.skipped] == ["already_applied"]


async def test_single_replay_of_a_deleted_row_returns_the_original(tmp_path):
    from fastapi import Response

    from src.interfaces.http.routers.milk_productions import create_production
    from src.interfaces.http.schemas.milk_productions import MilkProductionCreate

    async with sqlite_session_factory(tmp_path / "single.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            cow = make_animal(TENANT, "V-1")
            uow.session.add(cow)
            await uow.session.flush()
            row = make_production(TENANT, cow.id, DAY, "4")
            row.client_request_id = crid = uuid4()
            row.deleted_at = datetime.now(UTC)
            uow.session.add(row)
            await uow.commit()
        payload = MilkProductionCreate(
            date=DAY, animal_id=cow.id, input_unit="l", input_quantity="6", client_request_id=crid
        )
        response = Response()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            out = await create_production(payload, BackgroundTasks(), None, response, _ctx(), uow)
        assert response.status_code == 200
        assert out.id == row.id
        async with SQLAlchemyUnitOfWork(factory) as uow:
            assert await uow.milk_productions.get(TENANT, row.id) is None  # still deleted
