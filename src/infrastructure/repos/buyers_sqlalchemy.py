from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.errors import ConflictError
from src.application.interfaces.repositories.buyers import BuyersRepository
from src.domain.models.buyer import Buyer
from src.infrastructure.db.orm.buyer import BuyerORM


class BuyersSQLAlchemyRepository(BuyersRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _to_domain(self, orm: BuyerORM) -> Buyer:
        return Buyer(
            id=orm.id,
            tenant_id=orm.tenant_id,
            name=orm.name,
            code=orm.code,
            contact=orm.contact,
            is_active=orm.is_active,
            quality_rules=orm.quality_rules,
            roles=list(orm.roles or ["MILK"]),
            deleted_at=orm.deleted_at,
            created_at=orm.created_at,
            updated_at=orm.updated_at,
            version=orm.version,
        )

    async def add(self, buyer: Buyer) -> Buyer:
        orm = BuyerORM(
            id=buyer.id,
            tenant_id=buyer.tenant_id,
            name=buyer.name,
            code=buyer.code,
            contact=buyer.contact,
            is_active=buyer.is_active,
            quality_rules=buyer.quality_rules,
            roles=buyer.roles,
            deleted_at=buyer.deleted_at,
            created_at=buyer.created_at,
            updated_at=buyer.updated_at,
            version=buyer.version,
        )
        self.session.add(orm)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise ConflictError("Buyer name already exists") from exc
        return self._to_domain(orm)

    async def list(
        self, tenant_id: UUID, *, include_inactive: bool = True, role: str | None = None
    ) -> list[Buyer]:
        stmt = select(BuyerORM).where(
            BuyerORM.tenant_id == tenant_id, BuyerORM.deleted_at.is_(None)
        )
        if not include_inactive:
            stmt = stmt.where(BuyerORM.is_active.is_(True))
        stmt = stmt.order_by(BuyerORM.name)
        result = await self.session.execute(stmt)
        items = [self._to_domain(r) for r in result.scalars().all()]
        # A JSON list: filtered here, the same on PostgreSQL and SQLite.
        return [b for b in items if role in b.roles] if role else items

    async def get(self, tenant_id: UUID, buyer_id: UUID) -> Buyer | None:
        stmt = select(BuyerORM).where(
            BuyerORM.tenant_id == tenant_id, BuyerORM.id == buyer_id, BuyerORM.deleted_at.is_(None)
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def update(self, tenant_id: UUID, buyer_id: UUID, data: dict) -> Buyer | None:
        from datetime import UTC, datetime

        values = {**data, "updated_at": datetime.now(UTC), "version": BuyerORM.version + 1}
        stmt = (
            update(BuyerORM)
            .where(
                BuyerORM.tenant_id == tenant_id,
                BuyerORM.id == buyer_id,
                BuyerORM.deleted_at.is_(None),
            )
            .values(**values)
            .returning(BuyerORM)
        )
        try:
            result = await self.session.execute(stmt)
        except IntegrityError as exc:
            raise ConflictError("Buyer name already exists") from exc
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def set_active(self, tenant_id: UUID, buyer_id: UUID, is_active: bool) -> None:
        stmt = (
            update(BuyerORM)
            .where(BuyerORM.tenant_id == tenant_id, BuyerORM.id == buyer_id)
            .values(is_active=is_active)
        )
        await self.session.execute(stmt)
