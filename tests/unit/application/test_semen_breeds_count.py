from __future__ import annotations

from uuid import uuid4

from src.domain.models.semen_inventory import SemenInventory
from src.domain.models.sire_catalog import SireCatalog
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from tests.unit.db_helpers import make_animal, sqlite_session_factory

TENANT = uuid4()


async def test_breeds_count_uses_the_sire_breed_or_the_herd_bull_breed(tmp_path):
    async with sqlite_session_factory(tmp_path / "semen.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            bull = make_animal(TENANT, "T-1", sex="MALE", breed="Gyr")
            uow.session.add(bull)
            await uow.session.flush()
            breed = uuid4()
            stock = [
                (SireCatalog.create(tenant_id=TENANT, name="A", breed_id=breed), 5),
                (SireCatalog.create(tenant_id=TENANT, name="B", breed_id=breed), 5),
                (SireCatalog.create(tenant_id=TENANT, name="C", animal_id=bull.id), 5),
                (SireCatalog.create(tenant_id=TENANT, name="D"), 5),  # no breed
                (SireCatalog.create(tenant_id=TENANT, name="E", breed_id=uuid4()), 0),
            ]
            for sire, qty in stock:
                await uow.sire_catalog.add(sire)
                await uow.semen_inventory.add(
                    SemenInventory.create(
                        tenant_id=TENANT, sire_catalog_id=sire.id, initial_quantity=qty
                    )
                )
            await uow.commit()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            assert await uow.semen_inventory.count_distinct_breeds(TENANT) == 2
            assert await uow.semen_inventory.count_distinct_breeds(TENANT, in_stock_only=False) == 3
