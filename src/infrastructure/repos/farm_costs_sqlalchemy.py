from __future__ import annotations

from dataclasses import fields
from datetime import date
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.farm_cost import FarmCost
from src.infrastructure.db.orm.farm_cost import FarmCostORM

_FIELDS = tuple(f.name for f in fields(FarmCost))


class FarmCostsSQLAlchemyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _to_domain(orm: FarmCostORM) -> FarmCost:
        return FarmCost(**{f: getattr(orm, f) for f in _FIELDS})

    async def add(self, cost: FarmCost) -> FarmCost:
        orm = FarmCostORM(**{f: getattr(cost, f) for f in _FIELDS})
        self.session.add(orm)
        await self.session.flush()
        return self._to_domain(orm)

    async def update(self, cost: FarmCost) -> FarmCost:
        orm = await self.session.get(FarmCostORM, cost.id)
        if orm is None:
            raise ValueError(f"FarmCost {cost.id} not found")
        for f in _FIELDS:
            if f not in ("id", "tenant_id", "created_at"):
                setattr(orm, f, getattr(cost, f))
        await self.session.flush()
        return self._to_domain(orm)

    async def get(self, tenant_id: UUID, cost_id: UUID) -> FarmCost | None:
        stmt = select(FarmCostORM).where(
            FarmCostORM.tenant_id == tenant_id,
            FarmCostORM.id == cost_id,
            FarmCostORM.deleted_at.is_(None),
        )
        orm = (await self.session.execute(stmt)).scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    def _filtered(self, stmt, tenant_id, date_from, date_to, categories, lot_id):
        stmt = stmt.where(FarmCostORM.tenant_id == tenant_id, FarmCostORM.deleted_at.is_(None))
        if date_from:
            stmt = stmt.where(FarmCostORM.date >= date_from)
        if date_to:
            stmt = stmt.where(FarmCostORM.date <= date_to)
        if categories:
            stmt = stmt.where(FarmCostORM.category.in_(list(categories)))
        if lot_id:
            stmt = stmt.where(FarmCostORM.lot_id == lot_id)
        return stmt

    async def list(
        self,
        tenant_id: UUID,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        categories: list[str] | None = None,
        lot_id: UUID | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[FarmCost], int, object]:
        """(page newest first, total count, total amount) of the filtered costs."""
        args = (tenant_id, date_from, date_to, categories, lot_id)
        stmt = self._filtered(select(FarmCostORM), *args).order_by(
            FarmCostORM.date.desc(), FarmCostORM.created_at.desc()
        )
        if offset:
            stmt = stmt.offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)
        items = [self._to_domain(o) for o in (await self.session.execute(stmt)).scalars().all()]
        agg = self._filtered(
            select(func.count(FarmCostORM.id), func.coalesce(func.sum(FarmCostORM.amount), 0)),
            *args,
        )
        total, amount = (await self.session.execute(agg)).one()
        return items, int(total or 0), amount
