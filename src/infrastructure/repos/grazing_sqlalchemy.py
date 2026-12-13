from __future__ import annotations

from dataclasses import fields
from datetime import date
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.grazing import GrazingContract, GrazingStay
from src.infrastructure.db.orm.grazing import GrazingContractORM, GrazingStayORM

_CONTRACT_FIELDS = tuple(f.name for f in fields(GrazingContract))
_STAY_FIELDS = tuple(f.name for f in fields(GrazingStay))


class GrazingSQLAlchemyRepository:
    """Grazing contracts and their stays (potreraje)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---- contracts ----
    @staticmethod
    def _contract(orm: GrazingContractORM) -> GrazingContract:
        return GrazingContract(**{f: getattr(orm, f) for f in _CONTRACT_FIELDS})

    async def add_contract(self, contract: GrazingContract) -> GrazingContract:
        orm = GrazingContractORM(**{f: getattr(contract, f) for f in _CONTRACT_FIELDS})
        self.session.add(orm)
        await self.session.flush()
        return self._contract(orm)

    async def update_contract(self, contract: GrazingContract) -> GrazingContract:
        orm = await self.session.get(GrazingContractORM, contract.id)
        if orm is None:
            raise ValueError(f"GrazingContract {contract.id} not found")
        for f in _CONTRACT_FIELDS:
            if f not in ("id", "tenant_id", "created_at"):
                setattr(orm, f, getattr(contract, f))
        await self.session.flush()
        return self._contract(orm)

    async def get_contract(self, tenant_id: UUID, contract_id: UUID) -> GrazingContract | None:
        stmt = select(GrazingContractORM).where(
            GrazingContractORM.tenant_id == tenant_id,
            GrazingContractORM.id == contract_id,
            GrazingContractORM.deleted_at.is_(None),
        )
        orm = (await self.session.execute(stmt)).scalar_one_or_none()
        return self._contract(orm) if orm else None

    async def list_contracts(
        self, tenant_id: UUID, *, date_from: date | None = None, date_to: date | None = None
    ) -> list[GrazingContract]:
        """Contracts, newest first; with dates, only those running in that window."""
        stmt = select(GrazingContractORM).where(
            GrazingContractORM.tenant_id == tenant_id, GrazingContractORM.deleted_at.is_(None)
        )
        if date_to:
            stmt = stmt.where(GrazingContractORM.start_date <= date_to)
        if date_from:
            stmt = stmt.where(
                or_(GrazingContractORM.end_date.is_(None), GrazingContractORM.end_date >= date_from)
            )
        stmt = stmt.order_by(GrazingContractORM.start_date.desc(), GrazingContractORM.name)
        return [self._contract(o) for o in (await self.session.execute(stmt)).scalars().all()]

    # ---- stays ----
    @staticmethod
    def _stay(orm: GrazingStayORM) -> GrazingStay:
        return GrazingStay(**{f: getattr(orm, f) for f in _STAY_FIELDS})

    async def add_stays(self, stays: list[GrazingStay]) -> list[GrazingStay]:
        orms = [GrazingStayORM(**{f: getattr(s, f) for f in _STAY_FIELDS}) for s in stays]
        self.session.add_all(orms)
        await self.session.flush()
        return [self._stay(o) for o in orms]

    async def update_stay(self, stay: GrazingStay) -> GrazingStay:
        orm = await self.session.get(GrazingStayORM, stay.id)
        if orm is None:
            raise ValueError(f"GrazingStay {stay.id} not found")
        for f in ("start_date", "end_date", "deleted_at", "updated_at"):
            setattr(orm, f, getattr(stay, f))
        await self.session.flush()
        return self._stay(orm)

    async def list_stays(
        self,
        tenant_id: UUID,
        contract_ids: list[UUID] | None = None,
        *,
        animal_ids: list[UUID] | None = None,
    ) -> list[GrazingStay]:
        stmt = select(GrazingStayORM).where(
            GrazingStayORM.tenant_id == tenant_id, GrazingStayORM.deleted_at.is_(None)
        )
        if contract_ids is not None:
            if not contract_ids:
                return []
            stmt = stmt.where(GrazingStayORM.contract_id.in_(contract_ids))
        if animal_ids is not None:
            if not animal_ids:
                return []
            stmt = stmt.where(GrazingStayORM.animal_id.in_(animal_ids))
        stmt = stmt.order_by(GrazingStayORM.start_date.desc())
        return [self._stay(o) for o in (await self.session.execute(stmt)).scalars().all()]
