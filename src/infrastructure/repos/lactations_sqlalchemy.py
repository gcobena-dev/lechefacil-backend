from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from src.application.interfaces.repositories.lactations import LactationsRepository
from src.domain.models.lactation import Lactation
from src.infrastructure.db.orm.animal import AnimalORM
from src.infrastructure.db.orm.lactation import LactationORM
from src.infrastructure.db.orm.milk_production import MilkProductionORM


class LactationsSQLAlchemyRepository(LactationsRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _to_domain(self, orm: LactationORM) -> Lactation:
        return Lactation(
            id=orm.id,
            tenant_id=orm.tenant_id,
            animal_id=orm.animal_id,
            number=orm.number,
            start_date=orm.start_date,
            end_date=orm.end_date,
            status=orm.status,
            calving_event_id=orm.calving_event_id,
            created_at=orm.created_at,
            updated_at=orm.updated_at,
            version=orm.version,
        )

    def _to_orm(self, lactation: Lactation) -> LactationORM:
        return LactationORM(
            id=lactation.id,
            tenant_id=lactation.tenant_id,
            animal_id=lactation.animal_id,
            number=lactation.number,
            start_date=lactation.start_date,
            end_date=lactation.end_date,
            status=lactation.status,
            calving_event_id=lactation.calving_event_id,
            created_at=lactation.created_at,
            updated_at=lactation.updated_at,
            version=lactation.version,
        )

    async def add(self, lactation: Lactation) -> Lactation:
        orm = self._to_orm(lactation)
        self.session.add(orm)
        await self.session.flush()
        return self._to_domain(orm)

    async def get(self, tenant_id: UUID, lactation_id: UUID) -> Lactation | None:
        stmt = (
            select(LactationORM)
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.id == lactation_id)
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def get_open(self, tenant_id: UUID, animal_id: UUID) -> Lactation | None:
        stmt = (
            select(LactationORM)
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.animal_id == animal_id)
            .where(LactationORM.status == "open")
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def get_last_number(self, tenant_id: UUID, animal_id: UUID) -> int:
        stmt = (
            select(func.max(LactationORM.number))
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.animal_id == animal_id)
        )
        result = await self.session.execute(stmt)
        max_number = result.scalar_one_or_none()
        return max_number or 0

    async def list_by_animal(self, tenant_id: UUID, animal_id: UUID) -> list[Lactation]:
        stmt = (
            select(LactationORM)
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.animal_id == animal_id)
            .order_by(LactationORM.number.desc())
        )
        result = await self.session.execute(stmt)
        return [self._to_domain(orm) for orm in result.scalars().all()]

    async def update(self, lactation: Lactation) -> Lactation:
        stmt = (
            select(LactationORM)
            .where(LactationORM.tenant_id == lactation.tenant_id)
            .where(LactationORM.id == lactation.id)
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()

        if orm:
            orm.status = lactation.status
            orm.end_date = lactation.end_date
            orm.updated_at = lactation.updated_at
            orm.version = lactation.version
            await self.session.flush()
            return self._to_domain(orm)

        raise ValueError(f"Lactation {lactation.id} not found")

    async def delete(self, lactation: Lactation) -> None:
        await self.session.execute(
            delete(LactationORM)
            .where(LactationORM.tenant_id == lactation.tenant_id)
            .where(LactationORM.id == lactation.id)
        )
        await self.session.flush()

    async def metrics_for_lactations(
        self, tenant_id: UUID, lactation_ids: list[UUID]
    ) -> dict[UUID, dict]:
        """Volume, money and record count for each lactation, in one query.

        A production belongs to a lactation either explicitly (`lactation_id`)
        or, only when it has no `lactation_id`, by falling inside the
        lactation's date range for the same animal. The range is half-open at
        the end when the next lactation starts that same day (calving), so a
        record is never counted in two lactations. It runs as one join for every lactation
        of the animal, where the per-lactation query it replaced also reloaded
        the lactation each time.

        `amount` is what the milk was worth at the price of the day it was
        recorded, which is why the money is summed from the productions rather
        than recomputed from today's price.
        """
        if not lactation_ids:
            return {}

        belongs = (MilkProductionORM.lactation_id == LactationORM.id) | (
            MilkProductionORM.lactation_id.is_(None)
            & (MilkProductionORM.animal_id == LactationORM.animal_id)
            & date_in_lactation_clause(MilkProductionORM.date, LactationORM)
        )

        stmt = (
            select(
                LactationORM.id,
                func.coalesce(func.sum(MilkProductionORM.volume_l), 0).label("total_volume_l"),
                func.coalesce(func.sum(MilkProductionORM.amount), 0).label("total_amount"),
                func.count(MilkProductionORM.id).label("production_count"),
                func.max(MilkProductionORM.currency).label("currency"),
            )
            .select_from(LactationORM)
            .outerjoin(
                MilkProductionORM,
                belongs
                # A deleted record is not milk the cow gave: leaving it in was
                # inflating both the litres and the money on this card.
                & (MilkProductionORM.deleted_at.is_(None))
                & (MilkProductionORM.tenant_id == LactationORM.tenant_id),
            )
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.id.in_(lactation_ids))
            .group_by(LactationORM.id)
        )
        result = await self.session.execute(stmt)
        return {
            row.id: {
                "total_volume_l": Decimal(str(row.total_volume_l or 0)),
                "total_amount": Decimal(str(row.total_amount or 0)),
                "production_count": int(row.production_count or 0),
                "currency": row.currency,
            }
            for row in result.all()
        }

    async def productions_by_lactation(
        self, tenant_id: UUID, lactation_ids: list[UUID]
    ) -> dict[UUID, list]:
        """Productions of each lactation (same rule as `metrics_for_lactations`), one query."""
        from src.infrastructure.repos.milk_productions_sqlalchemy import (
            MilkProductionsSQLAlchemyRepository,
        )

        if not lactation_ids:
            return {}
        ids = list(set(lactation_ids))
        alive = (MilkProductionORM.deleted_at.is_(None)) & (
            MilkProductionORM.tenant_id == LactationORM.tenant_id
        )
        # Two index-friendly queries instead of one JOIN on an OR (which can use
        # no index): the productions linked to the lactation (by lactation_id),
        # then the unlinked ones of the same animal inside its dates (by
        # tenant, animal and date).
        linked = (
            select(LactationORM.id, MilkProductionORM)
            .select_from(LactationORM)
            .join(MilkProductionORM, (MilkProductionORM.lactation_id == LactationORM.id) & alive)
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.id.in_(ids))
        )
        by_dates = (
            select(LactationORM.id, MilkProductionORM)
            .select_from(LactationORM)
            .join(
                MilkProductionORM,
                MilkProductionORM.lactation_id.is_(None)
                & (MilkProductionORM.animal_id == LactationORM.animal_id)
                & date_in_lactation_clause(MilkProductionORM.date, LactationORM)
                & alive,
            )
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.id.in_(ids))
        )
        to_domain = MilkProductionsSQLAlchemyRepository(self.session)._to_domain
        out: dict[UUID, list] = {lid: [] for lid in lactation_ids}
        for stmt in (linked, by_dates):
            for lid, orm in (await self.session.execute(stmt)).all():
                out[lid].append(to_domain(orm))
        for items in out.values():
            items.sort(key=lambda p: (p.date, p.date_time))
        return out

    async def list_open_with_animal(self, tenant_id: UUID) -> list[dict]:
        """List open lactations with animal tag and name via JOIN."""
        stmt = (
            select(
                LactationORM.animal_id,
                AnimalORM.tag.label("animal_tag"),
                AnimalORM.name.label("animal_name"),
                LactationORM.start_date,
            )
            .join(AnimalORM, AnimalORM.id == LactationORM.animal_id)
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.status == "open")
        )
        result = await self.session.execute(stmt)
        return [
            {
                "animal_id": r.animal_id,
                "animal_tag": r.animal_tag,
                "animal_name": r.animal_name,
                "start_date": r.start_date,
            }
            for r in result.all()
        ]

    async def get_last_calving_per_animal(self, tenant_id: UUID) -> dict[UUID, date]:
        """Most recent calving date per animal, from open and closed lactations alike.

        Unlike ``list_open_with_animal`` this keeps returning the last calving
        after the cow has been dried off, which is what reproductive-cycle
        bookkeeping needs.
        """
        stmt = (
            select(
                LactationORM.animal_id,
                func.max(LactationORM.start_date).label("last_calving"),
            )
            .where(LactationORM.tenant_id == tenant_id)
            .group_by(LactationORM.animal_id)
        )
        result = await self.session.execute(stmt)
        return {r.animal_id: r.last_calving for r in result.all()}

    async def list_started_by(
        self, tenant_id: UUID, on_date: date, *, animal_ids: list[UUID] | None = None
    ) -> list[Lactation]:
        """Lactations that started on or before `on_date` (batch, for live status)."""
        if animal_ids is not None and not animal_ids:
            return []
        stmt = (
            select(LactationORM)
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.start_date <= on_date)
        )
        if animal_ids is not None:
            stmt = stmt.where(LactationORM.animal_id.in_(list(set(animal_ids))))
        result = await self.session.execute(stmt)
        return [self._to_domain(orm) for orm in result.scalars().all()]

    async def find_by_date(
        self, tenant_id: UUID, animal_id: UUID, target_date: date
    ) -> Lactation | None:
        """The lactation a production of `target_date` belongs to.

        The latest lactation started on or before the date that had not ended
        before it. On a calving day the previous lactation ends and the new one
        starts: the new one wins (it used to raise MultipleResultsFound).
        """
        stmt = (
            select(LactationORM)
            .where(LactationORM.tenant_id == tenant_id)
            .where(LactationORM.animal_id == animal_id)
            .where(LactationORM.start_date <= target_date)
            .where(
                or_(
                    LactationORM.end_date.is_(None),
                    LactationORM.end_date >= target_date,
                )
            )
            .order_by(LactationORM.start_date.desc(), LactationORM.number.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None


def date_in_lactation_clause(day_column, lactation):
    """SQL: `day_column` falls in `lactation` by dates.

    [start_date, end_date], except that the end day is left out when another
    lactation of the same animal starts that day (the calving that closed it).
    """
    nxt = aliased(LactationORM)
    next_starts_on_end = exists(
        select(nxt.id).where(
            nxt.tenant_id == lactation.tenant_id,
            nxt.animal_id == lactation.animal_id,
            nxt.id != lactation.id,
            nxt.start_date == lactation.end_date,
        )
    )
    return (day_column >= lactation.start_date) & (
        lactation.end_date.is_(None)
        | (day_column < lactation.end_date)
        | ((day_column == lactation.end_date) & ~next_starts_on_end)
    )
