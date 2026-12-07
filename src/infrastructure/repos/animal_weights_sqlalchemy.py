from __future__ import annotations

from dataclasses import fields
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.animal_weight import AnimalWeight
from src.infrastructure.db.orm.animal_weight import AnimalWeightORM

_FIELDS = tuple(f.name for f in fields(AnimalWeight))


class AnimalWeightsSQLAlchemyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _to_domain(orm: AnimalWeightORM) -> AnimalWeight:
        return AnimalWeight(**{f: getattr(orm, f) for f in _FIELDS})

    async def add(self, weight: AnimalWeight) -> AnimalWeight:
        orm = AnimalWeightORM(**{f: getattr(weight, f) for f in _FIELDS})
        self.session.add(orm)
        await self.session.flush()
        return self._to_domain(orm)

    async def update(self, weight: AnimalWeight) -> AnimalWeight:
        orm = await self.session.get(AnimalWeightORM, weight.id)
        if orm is None:
            raise ValueError(f"AnimalWeight {weight.id} not found")
        for f in _FIELDS:
            if f not in ("id", "tenant_id", "created_at"):
                setattr(orm, f, getattr(weight, f))
        await self.session.flush()
        return self._to_domain(orm)

    async def get(self, tenant_id: UUID, weight_id: UUID) -> AnimalWeight | None:
        stmt = select(AnimalWeightORM).where(
            AnimalWeightORM.tenant_id == tenant_id,
            AnimalWeightORM.id == weight_id,
            AnimalWeightORM.deleted_at.is_(None),
        )
        orm = (await self.session.execute(stmt)).scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def list(
        self, tenant_id: UUID, *, animal_ids: list[UUID] | None = None
    ) -> list[AnimalWeight]:
        """Weighings of the herd (or of `animal_ids`), oldest first."""
        if animal_ids is not None and not animal_ids:
            return []
        stmt = select(AnimalWeightORM).where(
            AnimalWeightORM.tenant_id == tenant_id, AnimalWeightORM.deleted_at.is_(None)
        )
        if animal_ids is not None:
            stmt = stmt.where(AnimalWeightORM.animal_id.in_(list(set(animal_ids))))
        stmt = stmt.order_by(AnimalWeightORM.date, AnimalWeightORM.created_at)
        return [self._to_domain(o) for o in (await self.session.execute(stmt)).scalars().all()]
