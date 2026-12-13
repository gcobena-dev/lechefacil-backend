"""Mi cuenta: name, phone and address are saved; only the fields sent change."""

from __future__ import annotations

from uuid import uuid4

from src.infrastructure.db.orm.user import UserORM
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.routers import auth as auth_api
from src.interfaces.http.schemas.auth import UpdateProfileRequest
from tests.unit.db_helpers import sqlite_session_factory


async def test_profile_saves_phone_and_address(tmp_path):
    uid = uuid4()
    async with sqlite_session_factory(tmp_path / "profile.db") as factory:
        async with factory() as session:
            session.add(UserORM(id=uid, email="a@x.com", hashed_password="x", first_name="Ana"))
            await session.commit()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            out = await auth_api.update_profile_endpoint(
                UpdateProfileRequest(phone=" 0991234567 ", address="Vía a Quevedo km 5"),
                user_id=uid,
                uow=uow,
            )
        # The name was not sent: it stays
        assert (out.first_name, out.phone, out.address) == (
            "Ana",
            "0991234567",
            "Vía a Quevedo km 5",
        )
        async with SQLAlchemyUnitOfWork(factory) as uow:
            out = await auth_api.update_profile_endpoint(
                UpdateProfileRequest(phone="", last_name="Pérez"), user_id=uid, uow=uow
            )
        assert (out.last_name, out.phone, out.address) == ("Pérez", None, "Vía a Quevedo km 5")
