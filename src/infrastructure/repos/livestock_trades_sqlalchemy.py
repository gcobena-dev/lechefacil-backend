from __future__ import annotations

from dataclasses import fields
from datetime import date
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.livestock_trade import LivestockTrade, LivestockTradeAnimal
from src.infrastructure.db.orm.livestock_trade import LivestockTradeAnimalORM, LivestockTradeORM

_TRADE_FIELDS = tuple(f.name for f in fields(LivestockTrade))
_LINE_FIELDS = tuple(f.name for f in fields(LivestockTradeAnimal))


class LivestockTradesSQLAlchemyRepository:
    """Purchases and sales of animals, with the animals of each."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _trade(orm: LivestockTradeORM) -> LivestockTrade:
        return LivestockTrade(**{f: getattr(orm, f) for f in _TRADE_FIELDS})

    @staticmethod
    def _line(orm: LivestockTradeAnimalORM) -> LivestockTradeAnimal:
        return LivestockTradeAnimal(**{f: getattr(orm, f) for f in _LINE_FIELDS})

    async def add(self, trade: LivestockTrade) -> LivestockTrade:
        orm = LivestockTradeORM(**{f: getattr(trade, f) for f in _TRADE_FIELDS})
        self.session.add(orm)
        await self.session.flush()
        return self._trade(orm)

    async def update(self, trade: LivestockTrade) -> LivestockTrade:
        orm = await self.session.get(LivestockTradeORM, trade.id)
        if orm is None:
            raise ValueError(f"LivestockTrade {trade.id} not found")
        for f in _TRADE_FIELDS:
            if f not in ("id", "tenant_id", "kind", "created_at"):
                setattr(orm, f, getattr(trade, f))
        await self.session.flush()
        return self._trade(orm)

    async def get(
        self, tenant_id: UUID, trade_id: UUID, *, for_update: bool = False
    ) -> LivestockTrade | None:
        stmt = select(LivestockTradeORM).where(
            LivestockTradeORM.tenant_id == tenant_id, LivestockTradeORM.id == trade_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        orm = (await self.session.execute(stmt)).scalar_one_or_none()
        return self._trade(orm) if orm else None

    async def list(
        self,
        tenant_id: UUID,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        kind: str | None = None,
        include_voided: bool = False,
    ) -> list[LivestockTrade]:
        """Trades newest first."""
        stmt = select(LivestockTradeORM).where(LivestockTradeORM.tenant_id == tenant_id)
        if not include_voided:
            stmt = stmt.where(LivestockTradeORM.voided_at.is_(None))
        if kind:
            stmt = stmt.where(LivestockTradeORM.kind == kind)
        if date_from:
            stmt = stmt.where(LivestockTradeORM.date >= date_from)
        if date_to:
            stmt = stmt.where(LivestockTradeORM.date <= date_to)
        stmt = stmt.order_by(LivestockTradeORM.date.desc(), LivestockTradeORM.created_at.desc())
        return [self._trade(o) for o in (await self.session.execute(stmt)).scalars().all()]

    # ---- animals of a trade ----
    async def add_lines(self, lines: list[LivestockTradeAnimal]) -> list[LivestockTradeAnimal]:
        orms = [LivestockTradeAnimalORM(**{f: getattr(x, f) for f in _LINE_FIELDS}) for x in lines]
        self.session.add_all(orms)
        await self.session.flush()
        return [self._line(o) for o in orms]

    async def update_line(self, line: LivestockTradeAnimal) -> LivestockTradeAnimal:
        orm = await self.session.get(LivestockTradeAnimalORM, line.id)
        if orm is None:
            raise ValueError(f"LivestockTradeAnimal {line.id} not found")
        for f in ("weight_kg", "amount", "event_id", "weight_id"):
            setattr(orm, f, getattr(line, f))
        await self.session.flush()
        return self._line(orm)

    async def delete_line(self, line_id: UUID) -> None:
        await self.session.execute(
            delete(LivestockTradeAnimalORM).where(LivestockTradeAnimalORM.id == line_id)
        )

    async def list_lines(
        self,
        tenant_id: UUID,
        *,
        trade_ids: list[UUID] | None = None,
        animal_ids: list[UUID] | None = None,
    ) -> list[LivestockTradeAnimal]:
        stmt = select(LivestockTradeAnimalORM).where(LivestockTradeAnimalORM.tenant_id == tenant_id)
        if trade_ids is not None:
            if not trade_ids:
                return []
            stmt = stmt.where(LivestockTradeAnimalORM.trade_id.in_(trade_ids))
        if animal_ids is not None:
            if not animal_ids:
                return []
            stmt = stmt.where(LivestockTradeAnimalORM.animal_id.in_(animal_ids))
        stmt = stmt.order_by(LivestockTradeAnimalORM.created_at)
        return [self._line(o) for o in (await self.session.execute(stmt)).scalars().all()]

    async def count_lines_for_animal(self, tenant_id: UUID, animal_id: UUID) -> int:
        stmt = select(func.count()).where(
            LivestockTradeAnimalORM.tenant_id == tenant_id,
            LivestockTradeAnimalORM.animal_id == animal_id,
        )
        return int((await self.session.execute(stmt)).scalar_one() or 0)

    async def remove_bought_animal(self, line: LivestockTradeAnimal) -> bool:
        """Undo a purchased animal entirely: its line, its entry weighing, its
        PURCHASE event and the animal itself.

        Runs in a savepoint: when anything else still points at the animal
        (a production, a grazing stay...) nothing is removed and False is returned.
        """
        from src.infrastructure.db.orm.animal import AnimalORM
        from src.infrastructure.db.orm.animal_event import AnimalEventORM
        from src.infrastructure.db.orm.animal_parentage import AnimalParentageORM
        from src.infrastructure.db.orm.animal_weight import AnimalWeightORM

        try:
            async with self.session.begin_nested():
                await self.session.execute(
                    delete(LivestockTradeAnimalORM).where(LivestockTradeAnimalORM.id == line.id)
                )
                if line.weight_id:
                    await self.session.execute(
                        delete(AnimalWeightORM).where(AnimalWeightORM.id == line.weight_id)
                    )
                if line.event_id:
                    await self.session.execute(
                        delete(AnimalEventORM).where(AnimalEventORM.id == line.event_id)
                    )
                await self.session.execute(
                    delete(AnimalParentageORM).where(
                        AnimalParentageORM.tenant_id == line.tenant_id,
                        AnimalParentageORM.child_id == line.animal_id,
                    )
                )
                result = await self.session.execute(
                    delete(AnimalORM).where(
                        AnimalORM.tenant_id == line.tenant_id, AnimalORM.id == line.animal_id
                    )
                )
        except IntegrityError:
            return False
        return bool(result.rowcount)
