"""In-memory SQLite session for repository-level unit tests.

`tests/conftest.py` clears the `lechefacil` schema from the metadata before the
ORM modules are imported, so every table is created without a schema here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.infrastructure.db.base import Base
from src.infrastructure.db.orm import (  # noqa: F401
    access_request,
    animal,
    animal_certificate,
    animal_event,
    animal_parentage,
    animal_status,
    animal_weight,
    attachment,
    breed,
    buyer,
    device_token,
    farm_cost,
    grazing,
    health_protocol,
    health_record,
    insemination,
    lactation,
    livestock_price,
    livestock_trade,
    lot,
    membership,
    milk_delivery,
    milk_price,
    milk_production,
    notification,
    one_time_token,
    scale_device,
    scale_device_record,
    scheduled_alert_log,
    semen_inventory,
    sire_catalog,
    tenant_config,
    udder_test,
    user,
)
from src.infrastructure.db.orm.animal import AnimalORM
from src.infrastructure.db.orm.milk_production import MilkProductionORM


@asynccontextmanager
async def sqlite_session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@asynccontextmanager
async def sqlite_session_factory(path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A file-backed SQLite session factory, for code that opens its own sessions."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def make_animal(tenant_id: UUID, tag: str, *, sex: str = "FEMALE", **kw) -> AnimalORM:
    now = datetime.now(UTC)
    return AnimalORM(
        id=kw.pop("id", uuid4()),
        tenant_id=tenant_id,
        tag=tag,
        sex=sex,
        labels=[],
        created_at=now,
        updated_at=now,
        version=1,
        **kw,
    )


def make_production(
    tenant_id: UUID,
    animal_id: UUID,
    day: date,
    volume: str,
    *,
    shift: str = "AM",
    lactation_id: UUID | None = None,
) -> MilkProductionORM:
    now = datetime.now(UTC)
    hour = 6 if shift == "AM" else 18
    return MilkProductionORM(
        id=uuid4(),
        tenant_id=tenant_id,
        animal_id=animal_id,
        lactation_id=lactation_id,
        date_time=datetime(day.year, day.month, day.day, hour, tzinfo=UTC),
        date=day,
        shift=shift,
        input_unit="l",
        input_quantity=Decimal(volume),
        density=Decimal("1.03"),
        volume_l=Decimal(volume),
        currency="USD",
        created_at=now,
        updated_at=now,
        version=1,
    )
