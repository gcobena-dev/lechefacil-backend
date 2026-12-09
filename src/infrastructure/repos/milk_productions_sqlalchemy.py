from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.interfaces.repositories.milk_productions import MilkProductionsRepository
from src.domain.models.milk_production import MilkProduction
from src.infrastructure.db.orm.milk_production import MilkProductionORM


class MilkProductionsSQLAlchemyRepository(MilkProductionsRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _to_domain(self, orm: MilkProductionORM) -> MilkProduction:
        return MilkProduction(
            id=orm.id,
            tenant_id=orm.tenant_id,
            animal_id=orm.animal_id,
            buyer_id=orm.buyer_id,
            lactation_id=orm.lactation_id,
            date_time=orm.date_time,
            date=orm.date,
            shift=orm.shift,
            input_unit=orm.input_unit,
            input_quantity=orm.input_quantity,
            density=orm.density,
            volume_l=orm.volume_l,
            price_snapshot=orm.price_snapshot,
            currency=orm.currency,
            amount=orm.amount,
            notes=orm.notes,
            client_request_id=orm.client_request_id,
            deleted_at=orm.deleted_at,
            recorded_by=orm.recorded_by,
            created_at=orm.created_at,
            updated_at=orm.updated_at,
            version=orm.version,
        )

    async def add(self, mp: MilkProduction) -> MilkProduction:
        orm = MilkProductionORM(
            id=mp.id,
            tenant_id=mp.tenant_id,
            animal_id=mp.animal_id,
            buyer_id=mp.buyer_id,
            lactation_id=mp.lactation_id,
            date_time=mp.date_time,
            date=mp.date,
            shift=mp.shift,
            input_unit=mp.input_unit,
            input_quantity=mp.input_quantity,
            density=mp.density,
            volume_l=mp.volume_l,
            price_snapshot=mp.price_snapshot,
            currency=mp.currency,
            amount=mp.amount,
            notes=mp.notes,
            client_request_id=mp.client_request_id,
            deleted_at=mp.deleted_at,
            recorded_by=mp.recorded_by,
            created_at=mp.created_at,
            updated_at=mp.updated_at,
            version=mp.version,
        )
        self.session.add(orm)
        await self.session.flush()
        return self._to_domain(orm)

    async def get(self, tenant_id: UUID, production_id: UUID) -> MilkProduction | None:
        result = await self.session.execute(
            select(MilkProductionORM).where(
                MilkProductionORM.tenant_id == tenant_id,
                MilkProductionORM.id == production_id,
                MilkProductionORM.deleted_at.is_(None),
            )
        )
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def get_by_client_request_id(
        self, tenant_id: UUID, client_request_id: UUID, *, include_deleted: bool = False
    ) -> MilkProduction | None:
        """Look up a record by the id the device generated, for idempotent replay.

        The unique index also covers deleted rows: `include_deleted=True` tells
        whether the id is taken at all.
        """
        conds = [
            MilkProductionORM.tenant_id == tenant_id,
            MilkProductionORM.client_request_id == client_request_id,
        ]
        if not include_deleted:
            conds.append(MilkProductionORM.deleted_at.is_(None))
        result = await self.session.execute(select(MilkProductionORM).where(*conds))
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def list(
        self,
        tenant_id: UUID,
        *,
        date_from: date | None,
        date_to: date | None,
        animal_id: UUID | None,
        order_by: str | None = None,
        order: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        recorded_by: UUID | None = None,
    ) -> list[MilkProduction]:
        from sqlalchemy import asc, desc

        from src.infrastructure.db.orm.animal import AnimalORM

        conds = [MilkProductionORM.tenant_id == tenant_id, MilkProductionORM.deleted_at.is_(None)]
        if date_from:
            conds.append(MilkProductionORM.date >= date_from)
        if date_to:
            conds.append(MilkProductionORM.date <= date_to)
        if animal_id is not None:
            conds.append(MilkProductionORM.animal_id == animal_id)
        if recorded_by is not None:
            conds.append(MilkProductionORM.recorded_by == recorded_by)
        stmt = select(MilkProductionORM).where(and_(*conds))
        # Determine ordering
        ob = (order_by or "recent").lower()
        od = (order or "desc").lower()
        dir_fn = desc if od == "desc" else asc
        if ob == "volume":
            stmt = stmt.order_by(dir_fn(MilkProductionORM.volume_l), dir_fn(MilkProductionORM.id))
        elif ob == "name":
            # Join animal to order by name/tag
            stmt = stmt.join(
                AnimalORM,
                and_(
                    AnimalORM.id == MilkProductionORM.animal_id,
                    AnimalORM.tenant_id == MilkProductionORM.tenant_id,
                ),
                isouter=True,
            ).order_by(dir_fn(AnimalORM.name), dir_fn(AnimalORM.tag), dir_fn(MilkProductionORM.id))
        elif ob == "code":
            # Order by animal tag (code), then name
            stmt = stmt.join(
                AnimalORM,
                and_(
                    AnimalORM.id == MilkProductionORM.animal_id,
                    AnimalORM.tenant_id == MilkProductionORM.tenant_id,
                ),
                isouter=True,
            ).order_by(dir_fn(AnimalORM.tag), dir_fn(AnimalORM.name), dir_fn(MilkProductionORM.id))
        else:
            # Default: most recent first
            stmt = stmt.order_by(dir_fn(MilkProductionORM.date_time), dir_fn(MilkProductionORM.id))
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset is not None:
            stmt = stmt.offset(offset)
        result = await self.session.execute(stmt)
        return [self._to_domain(r) for r in result.scalars().all()]

    async def count(
        self,
        tenant_id: UUID,
        *,
        date_from: date | None,
        date_to: date | None,
        animal_id: UUID | None,
    ) -> int:
        conds = [MilkProductionORM.tenant_id == tenant_id, MilkProductionORM.deleted_at.is_(None)]
        if date_from:
            conds.append(MilkProductionORM.date >= date_from)
        if date_to:
            conds.append(MilkProductionORM.date <= date_to)
        if animal_id is not None:
            conds.append(MilkProductionORM.animal_id == animal_id)
        stmt = select(func.count()).select_from(MilkProductionORM).where(and_(*conds))
        result = await self.session.execute(stmt)
        return int(result.scalar_one() or 0)

    async def update(
        self, tenant_id: UUID, production_id: UUID, data: dict
    ) -> MilkProduction | None:
        stmt = (
            update(MilkProductionORM)
            .where(
                MilkProductionORM.tenant_id == tenant_id,
                MilkProductionORM.id == production_id,
                MilkProductionORM.deleted_at.is_(None),
            )
            .values(**data)
            .returning(MilkProductionORM)
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def link_to_new_lactation(
        self,
        tenant_id: UUID,
        animal_id: UUID,
        from_date: date,
        new_lactation_id: UUID,
        previous_lactation_id: UUID | None,
    ) -> int:
        """Move the animal's productions from `from_date` on into a new lactation.

        Used when a calving is registered after milk of the new lactation was
        already recorded: those rows had no lactation, or were linked to the
        previous one while it was still open.
        """
        source = MilkProductionORM.lactation_id.is_(None)
        if previous_lactation_id is not None:
            source = source | (MilkProductionORM.lactation_id == previous_lactation_id)
        stmt = (
            update(MilkProductionORM)
            .where(
                MilkProductionORM.tenant_id == tenant_id,
                MilkProductionORM.animal_id == animal_id,
                MilkProductionORM.date >= from_date,
                MilkProductionORM.deleted_at.is_(None),
                source,
            )
            .values(lactation_id=new_lactation_id)
        )
        result = await self.session.execute(stmt)
        return int(result.rowcount or 0)

    async def relink_lactation(
        self, tenant_id: UUID, from_lactation_id: UUID, to_lactation_id: UUID | None
    ) -> int:
        """Point every production of one lactation (deleted ones too) at another."""
        stmt = (
            update(MilkProductionORM)
            .where(
                MilkProductionORM.tenant_id == tenant_id,
                MilkProductionORM.lactation_id == from_lactation_id,
            )
            .values(lactation_id=to_lactation_id)
        )
        result = await self.session.execute(stmt)
        return int(result.rowcount or 0)

    async def daily_totals(
        self, tenant_id: UUID, date_from: date, date_to: date
    ) -> list[tuple[UUID, date, Decimal]]:
        """Liters per cow per day (all shifts added up) in a date range."""
        stmt = (
            select(
                MilkProductionORM.animal_id,
                MilkProductionORM.date,
                func.sum(MilkProductionORM.volume_l),
            )
            .where(MilkProductionORM.tenant_id == tenant_id)
            .where(MilkProductionORM.deleted_at.is_(None))
            .where(MilkProductionORM.animal_id.is_not(None))
            .where(MilkProductionORM.date >= date_from, MilkProductionORM.date <= date_to)
            .group_by(MilkProductionORM.animal_id, MilkProductionORM.date)
        )
        rows = (await self.session.execute(stmt)).all()
        return [(a, d, Decimal(str(v))) for a, d, v in rows if v is not None]

    async def count_for_animal(self, tenant_id: UUID, animal_id: UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(MilkProductionORM)
            .where(
                MilkProductionORM.tenant_id == tenant_id,
                MilkProductionORM.animal_id == animal_id,
                MilkProductionORM.deleted_at.is_(None),
            )
        )
        return int((await self.session.execute(stmt)).scalar_one() or 0)

    async def delete(self, tenant_id: UUID, production_id: UUID) -> bool:
        from sqlalchemy import func

        stmt = (
            update(MilkProductionORM)
            .where(
                MilkProductionORM.tenant_id == tenant_id,
                MilkProductionORM.id == production_id,
                MilkProductionORM.deleted_at.is_(None),
            )
            .values(deleted_at=func.now())
        )
        result = await self.session.execute(stmt)
        return result.rowcount > 0
