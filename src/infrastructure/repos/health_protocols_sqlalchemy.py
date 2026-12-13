from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.health_protocol import HealthProtocol
from src.infrastructure.db.orm.health_protocol import HealthProtocolORM
from src.infrastructure.db.orm.health_record import HealthRecordORM

_FIELDS = (
    "id",
    "tenant_id",
    "name",
    "event_type",
    "product",
    "interval_days",
    "scope",
    "lot_id",
    "min_age_months",
    "max_age_months",
    "withdrawal_days",
    "meat_withdrawal_days",
    "active",
    "notes",
    "deleted_at",
    "created_at",
    "updated_at",
    "version",
)


class HealthProtocolsSQLAlchemyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _to_domain(orm: HealthProtocolORM) -> HealthProtocol:
        return HealthProtocol(**{f: getattr(orm, f) for f in _FIELDS})

    async def add(self, protocol: HealthProtocol) -> HealthProtocol:
        orm = HealthProtocolORM(**{f: getattr(protocol, f) for f in _FIELDS})
        self.session.add(orm)
        await self.session.flush()
        return self._to_domain(orm)

    async def update(self, protocol: HealthProtocol) -> HealthProtocol:
        orm = await self.session.get(HealthProtocolORM, protocol.id)
        if orm is None:
            raise ValueError(f"HealthProtocol {protocol.id} not found")
        for f in _FIELDS:
            if f not in ("id", "tenant_id", "created_at"):
                setattr(orm, f, getattr(protocol, f))
        await self.session.flush()
        return self._to_domain(orm)

    async def get(self, tenant_id: UUID, protocol_id: UUID) -> HealthProtocol | None:
        stmt = select(HealthProtocolORM).where(
            HealthProtocolORM.tenant_id == tenant_id,
            HealthProtocolORM.id == protocol_id,
            HealthProtocolORM.deleted_at.is_(None),
        )
        orm = (await self.session.execute(stmt)).scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def list(self, tenant_id: UUID, *, active: bool | None = None) -> list[HealthProtocol]:
        stmt = select(HealthProtocolORM).where(
            HealthProtocolORM.tenant_id == tenant_id, HealthProtocolORM.deleted_at.is_(None)
        )
        if active is not None:
            stmt = stmt.where(HealthProtocolORM.active.is_(active))
        stmt = stmt.order_by(HealthProtocolORM.name)
        return [self._to_domain(o) for o in (await self.session.execute(stmt)).scalars().all()]

    async def last_applications(
        self, tenant_id: UUID, protocols: list[HealthProtocol]
    ) -> list[tuple[UUID, UUID | None, str, str | None, str | None, datetime]]:
        """Latest application candidates, grouped in SQL.

        Rows `(animal_id, protocol_id, event_type, vaccine_name, medication,
        last occurred_at)` of the (not deleted) records that either point at
        one of `protocols` or have the event type of one of them (to match
        records registered without a protocol by product name, in Python).
        """
        if not protocols:
            return []
        ids = [p.id for p in protocols]
        types = sorted({p.event_type for p in protocols if p.product})
        conds = [HealthRecordORM.protocol_id.in_(ids)]
        if types:
            conds.append(HealthRecordORM.event_type.in_(types))
        stmt = (
            select(
                HealthRecordORM.animal_id,
                HealthRecordORM.protocol_id,
                HealthRecordORM.event_type,
                func.lower(func.trim(HealthRecordORM.vaccine_name)),
                func.lower(func.trim(HealthRecordORM.medication)),
                func.max(HealthRecordORM.occurred_at),
            )
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(HealthRecordORM.deleted_at.is_(None))
            .where(or_(*conds))
            .group_by(
                HealthRecordORM.animal_id,
                HealthRecordORM.protocol_id,
                HealthRecordORM.event_type,
                func.lower(func.trim(HealthRecordORM.vaccine_name)),
                func.lower(func.trim(HealthRecordORM.medication)),
            )
        )
        return [tuple(r) for r in (await self.session.execute(stmt)).all()]
