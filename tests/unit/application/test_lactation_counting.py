from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from src.domain.models.lactation import Lactation
from src.infrastructure.repos.lactations_sqlalchemy import LactationsSQLAlchemyRepository
from tests.unit.db_helpers import make_animal, make_production, sqlite_session

TENANT = uuid4()
CALVING = date(2026, 6, 1)
DRY_OFF = date(2026, 3, 1)


async def _setup(session):
    cow = make_animal(TENANT, "L-1")
    session.add(cow)
    await session.flush()
    repo = LactationsSQLAlchemyRepository(session)
    first = Lactation.create(TENANT, cow.id, 1, date(2025, 6, 1))
    first.close(CALVING)  # closed by the calving that opened the second one
    first = await repo.add(first)
    second = await repo.add(Lactation.create(TENANT, cow.id, 2, CALVING))
    return cow, repo, first, second


async def test_calving_day_milk_is_counted_once():
    async with sqlite_session() as session:
        cow, repo, first, second = await _setup(session)
        session.add_all(
            [
                # Linked explicitly to the new lactation: must not also match
                # the closed one by date (it ends that same day).
                make_production(TENANT, cow.id, CALVING, "10", lactation_id=second.id),
                # No lactation_id, on the calving day: belongs to the new one only.
                make_production(TENANT, cow.id, CALVING, "5", shift="PM"),
                # No lactation_id, the day before: the old one.
                make_production(TENANT, cow.id, date(2026, 5, 31), "7"),
            ]
        )
        await session.flush()
        metrics = await repo.metrics_for_lactations(TENANT, [first.id, second.id])
        assert metrics[first.id]["total_volume_l"] == Decimal("7")
        assert metrics[second.id]["total_volume_l"] == Decimal("15")
        assert metrics[first.id]["production_count"] == 1
        assert metrics[second.id]["production_count"] == 2


async def test_dry_off_day_still_belongs_to_the_lactation():
    async with sqlite_session() as session:
        cow = make_animal(TENANT, "L-2")
        session.add(cow)
        await session.flush()
        repo = LactationsSQLAlchemyRepository(session)
        lactation = Lactation.create(TENANT, cow.id, 1, date(2025, 6, 1))
        lactation.close(DRY_OFF)
        lactation = await repo.add(lactation)
        session.add(make_production(TENANT, cow.id, DRY_OFF, "4"))
        await session.flush()
        metrics = await repo.metrics_for_lactations(TENANT, [lactation.id])
        assert metrics[lactation.id]["total_volume_l"] == Decimal("4")


async def test_find_by_date_prefers_the_lactation_that_starts_that_day():
    async with sqlite_session() as session:
        cow, repo, first, second = await _setup(session)
        assert (await repo.find_by_date(TENANT, cow.id, CALVING)).id == second.id
        assert (await repo.find_by_date(TENANT, cow.id, date(2026, 5, 31))).id == first.id
        assert await repo.find_by_date(TENANT, cow.id, date(2025, 1, 1)) is None


async def test_productions_by_lactation_follow_the_same_rule():
    async with sqlite_session() as session:
        cow, repo, first, second = await _setup(session)
        other = make_animal(TENANT, "L-9")
        session.add(other)
        await session.flush()
        linked = make_production(TENANT, cow.id, CALVING, "10", lactation_id=second.id)
        unlinked_pm = make_production(TENANT, cow.id, CALVING, "5", shift="PM")
        before = make_production(TENANT, cow.id, date(2026, 5, 31), "7")
        foreign = make_production(TENANT, other.id, date(2026, 5, 31), "3")
        deleted = make_production(TENANT, cow.id, date(2026, 6, 2), "9")
        deleted.deleted_at = deleted.created_at
        session.add_all([linked, unlinked_pm, before, foreign, deleted])
        await session.flush()

        out = await repo.productions_by_lactation(TENANT, [first.id, second.id])
        assert [p.id for p in out[first.id]] == [before.id]
        assert [p.id for p in out[second.id]] == [linked.id, unlinked_pm.id]
