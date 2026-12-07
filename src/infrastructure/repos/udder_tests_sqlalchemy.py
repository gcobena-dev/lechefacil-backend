from __future__ import annotations

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.udder_test import UdderTest
from src.infrastructure.db.orm.udder_test import UdderTestORM

_QUARTER_COLUMNS = {"AI": "q_ai", "AD": "q_ad", "PI": "q_pi", "PD": "q_pd"}
_FIELDS = (
    "id",
    "tenant_id",
    "animal_id",
    "tested_on",
    "method",
    "scc",
    "notes",
    "recorded_by",
    "deleted_at",
    "created_at",
    "updated_at",
    "version",
)


class UdderTestsSQLAlchemyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _to_domain(orm: UdderTestORM) -> UdderTest:
        return UdderTest(
            **{f: getattr(orm, f) for f in _FIELDS},
            quarters={q: getattr(orm, col) for q, col in _QUARTER_COLUMNS.items()},
        )

    @staticmethod
    def _write(orm: UdderTestORM, test: UdderTest) -> None:
        for f in _FIELDS:
            if f not in ("id", "tenant_id", "created_at"):
                setattr(orm, f, getattr(test, f))
        for q, col in _QUARTER_COLUMNS.items():
            setattr(orm, col, test.quarters.get(q))

    async def add(self, test: UdderTest) -> UdderTest:
        orm = UdderTestORM(id=test.id, tenant_id=test.tenant_id, created_at=test.created_at)
        self._write(orm, test)
        self.session.add(orm)
        await self.session.flush()
        return self._to_domain(orm)

    async def update(self, test: UdderTest) -> UdderTest:
        orm = await self.session.get(UdderTestORM, test.id)
        if orm is None:
            raise ValueError(f"UdderTest {test.id} not found")
        self._write(orm, test)
        await self.session.flush()
        return self._to_domain(orm)

    async def get(self, tenant_id: UUID, test_id: UUID) -> UdderTest | None:
        stmt = select(UdderTestORM).where(
            UdderTestORM.tenant_id == tenant_id,
            UdderTestORM.id == test_id,
            UdderTestORM.deleted_at.is_(None),
        )
        orm = (await self.session.execute(stmt)).scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def list(
        self,
        tenant_id: UUID,
        *,
        animal_ids: list[UUID] | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[UdderTest]:
        """Tests of the herd (or of `animal_ids`), newest first."""
        if animal_ids is not None and not animal_ids:
            return []
        stmt = select(UdderTestORM).where(
            UdderTestORM.tenant_id == tenant_id, UdderTestORM.deleted_at.is_(None)
        )
        if animal_ids is not None:
            stmt = stmt.where(UdderTestORM.animal_id.in_(list(set(animal_ids))))
        if date_from:
            stmt = stmt.where(UdderTestORM.tested_on >= date_from)
        if date_to:
            stmt = stmt.where(UdderTestORM.tested_on <= date_to)
        stmt = stmt.order_by(UdderTestORM.tested_on.desc(), UdderTestORM.created_at.desc())
        return [self._to_domain(o) for o in (await self.session.execute(stmt)).scalars().all()]
