from __future__ import annotations

from dataclasses import fields
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.livestock_price import LivestockPrice
from src.infrastructure.db.orm.livestock_price import LivestockPriceORM

_FIELDS = tuple(f.name for f in fields(LivestockPrice))


class LivestockPricesSQLAlchemyRepository:
    """Reference prices of live cattle (by category, from a date on)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _to_domain(orm: LivestockPriceORM) -> LivestockPrice:
        return LivestockPrice(**{f: getattr(orm, f) for f in _FIELDS})

    async def add(self, price: LivestockPrice) -> LivestockPrice:
        orm = LivestockPriceORM(**{f: getattr(price, f) for f in _FIELDS})
        self.session.add(orm)
        await self.session.flush()
        return self._to_domain(orm)

    async def list(self, tenant_id: UUID) -> list[LivestockPrice]:
        """Every price, newest first."""
        stmt = (
            select(LivestockPriceORM)
            .where(LivestockPriceORM.tenant_id == tenant_id)
            .order_by(LivestockPriceORM.date.desc(), LivestockPriceORM.created_at.desc())
        )
        return [self._to_domain(o) for o in (await self.session.execute(stmt)).scalars().all()]

    async def delete(self, tenant_id: UUID, price_id: UUID) -> bool:
        res = await self.session.execute(
            delete(LivestockPriceORM).where(
                LivestockPriceORM.tenant_id == tenant_id, LivestockPriceORM.id == price_id
            )
        )
        return (res.rowcount or 0) > 0
