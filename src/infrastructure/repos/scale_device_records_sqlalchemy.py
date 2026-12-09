from __future__ import annotations

from datetime import date
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.scale_device_record import ScaleDeviceRecord
from src.infrastructure.db.orm.milk_production import MilkProductionORM
from src.infrastructure.db.orm.scale_device_record import ScaleDeviceRecordORM


class ScaleDeviceRecordsSQLAlchemyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _to_domain(self, orm: ScaleDeviceRecordORM) -> ScaleDeviceRecord:
        return ScaleDeviceRecord(
            id=orm.id,
            tenant_id=orm.tenant_id,
            device_id=orm.device_id,
            device_record_id=orm.device_record_id,
            codigo=orm.codigo,
            peso=orm.peso,
            fecha=orm.fecha,
            hora=orm.hora,
            turno=orm.turno,
            status=orm.status,
            matched_animal_id=orm.matched_animal_id,
            milk_production_id=orm.milk_production_id,
            batch_id=orm.batch_id,
            record_date=orm.record_date,
            status_reason=orm.status_reason,
            created_at=orm.created_at,
            updated_at=orm.updated_at,
        )

    async def add_batch(self, records: list[ScaleDeviceRecord]) -> list[ScaleDeviceRecord]:
        orms = []
        for rec in records:
            orm = ScaleDeviceRecordORM(
                id=rec.id,
                tenant_id=rec.tenant_id,
                device_id=rec.device_id,
                device_record_id=rec.device_record_id,
                codigo=rec.codigo,
                peso=rec.peso,
                fecha=rec.fecha,
                hora=rec.hora,
                turno=rec.turno,
                status=rec.status,
                matched_animal_id=rec.matched_animal_id,
                milk_production_id=rec.milk_production_id,
                batch_id=rec.batch_id,
                record_date=rec.record_date,
                status_reason=rec.status_reason,
                created_at=rec.created_at,
                updated_at=rec.updated_at,
            )
            self.session.add(orm)
            orms.append(orm)
        await self.session.flush()
        return [self._to_domain(o) for o in orms]

    async def list_pending(
        self, tenant_id: UUID, device_id: UUID | None = None
    ) -> list[ScaleDeviceRecord]:
        conds = [
            ScaleDeviceRecordORM.tenant_id == tenant_id,
            ScaleDeviceRecordORM.status == "pending",
        ]
        if device_id is not None:
            conds.append(ScaleDeviceRecordORM.device_id == device_id)
        result = await self.session.execute(
            select(ScaleDeviceRecordORM)
            .where(and_(*conds))
            .order_by(ScaleDeviceRecordORM.created_at.desc())
        )
        return [self._to_domain(r) for r in result.scalars().all()]

    async def list_by_batch(self, tenant_id: UUID, batch_id: UUID) -> list[ScaleDeviceRecord]:
        result = await self.session.execute(
            select(ScaleDeviceRecordORM).where(
                ScaleDeviceRecordORM.tenant_id == tenant_id,
                ScaleDeviceRecordORM.batch_id == batch_id,
            )
        )
        return [self._to_domain(r) for r in result.scalars().all()]

    async def list_for_device(
        self,
        tenant_id: UUID,
        device_id: UUID,
        *,
        status: str | None = None,
        batch_id: UUID | None = None,
        fecha: str | None = None,
        record_date: date | None = None,
        date_from: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ScaleDeviceRecord]:
        conds = [
            ScaleDeviceRecordORM.tenant_id == tenant_id,
            ScaleDeviceRecordORM.device_id == device_id,
        ]
        if status is not None:
            conds.append(ScaleDeviceRecordORM.status == status)
        if batch_id is not None:
            conds.append(ScaleDeviceRecordORM.batch_id == batch_id)
        if fecha is not None:
            conds.append(ScaleDeviceRecordORM.fecha == fecha)
        if record_date is not None:
            conds.append(ScaleDeviceRecordORM.record_date == record_date)
        if date_from is not None:
            conds.append(ScaleDeviceRecordORM.record_date >= date_from)
        result = await self.session.execute(
            select(ScaleDeviceRecordORM)
            .where(and_(*conds))
            .order_by(ScaleDeviceRecordORM.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return [self._to_domain(r) for r in result.scalars().all()]

    async def count_for_device(
        self,
        tenant_id: UUID,
        device_id: UUID,
        *,
        status: str | None = None,
        batch_id: UUID | None = None,
        fecha: str | None = None,
        record_date: date | None = None,
        date_from: date | None = None,
    ) -> int:
        conds = [
            ScaleDeviceRecordORM.tenant_id == tenant_id,
            ScaleDeviceRecordORM.device_id == device_id,
        ]
        if status is not None:
            conds.append(ScaleDeviceRecordORM.status == status)
        if batch_id is not None:
            conds.append(ScaleDeviceRecordORM.batch_id == batch_id)
        if fecha is not None:
            conds.append(ScaleDeviceRecordORM.fecha == fecha)
        if record_date is not None:
            conds.append(ScaleDeviceRecordORM.record_date == record_date)
        if date_from is not None:
            conds.append(ScaleDeviceRecordORM.record_date >= date_from)
        result = await self.session.execute(
            select(func.count()).select_from(ScaleDeviceRecordORM).where(and_(*conds))
        )
        return int(result.scalar_one() or 0)

    async def find_duplicates(
        self, device_id: UUID, record_ids: list[int]
    ) -> dict[tuple[int, str], UUID]:
        """Return {(device_record_id, fecha): server_record_id} for existing records."""
        if not record_ids:
            return {}
        result = await self.session.execute(
            select(
                ScaleDeviceRecordORM.device_record_id,
                ScaleDeviceRecordORM.fecha,
                ScaleDeviceRecordORM.id,
            ).where(
                ScaleDeviceRecordORM.device_id == device_id,
                ScaleDeviceRecordORM.device_record_id.in_(record_ids),
            )
        )
        return {(row[0], row[1]): row[2] for row in result.all()}

    async def update_from_device(
        self, record_id: UUID, *, peso, hora: str, turno: str
    ) -> ScaleDeviceRecord | None:
        """Overwrite device-editable fields on an existing record.

        A record the import rejected goes back to pending: the scale resent it,
        usually corrected, so it deserves another try.
        """
        current = await self.session.get(ScaleDeviceRecordORM, record_id)
        if current is None:
            return None
        values: dict = {"peso": peso, "hora": hora, "turno": turno}
        if current.status == "rejected":
            values.update(status="pending", status_reason=None)
        result = await self.session.execute(
            update(ScaleDeviceRecordORM)
            .where(ScaleDeviceRecordORM.id == record_id)
            .values(**values)
            .returning(ScaleDeviceRecordORM)
            .execution_options(populate_existing=True)
        )
        orm = result.scalar_one()
        return self._to_domain(orm)

    async def get_many(
        self, tenant_id: UUID, device_id: UUID, record_ids: list[UUID]
    ) -> list[ScaleDeviceRecord]:
        if not record_ids:
            return []
        result = await self.session.execute(
            select(ScaleDeviceRecordORM).where(
                ScaleDeviceRecordORM.tenant_id == tenant_id,
                ScaleDeviceRecordORM.device_id == device_id,
                ScaleDeviceRecordORM.id.in_(record_ids),
            )
        )
        return [self._to_domain(r) for r in result.scalars().all()]

    async def list_for_import(
        self,
        tenant_id: UUID,
        device_id: UUID,
        *,
        statuses: tuple[str, ...] = ("pending",),
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[ScaleDeviceRecord]:
        conds = [
            ScaleDeviceRecordORM.tenant_id == tenant_id,
            ScaleDeviceRecordORM.device_id == device_id,
            or_(
                ScaleDeviceRecordORM.status.in_(statuses),
                # Imported into a production that was deleted since: pending again.
                and_(
                    ScaleDeviceRecordORM.status == "imported",
                    ~self._production_alive(),
                ),
            ),
        ]
        if date_from is not None:
            conds.append(ScaleDeviceRecordORM.record_date >= date_from)
        if date_to is not None:
            conds.append(ScaleDeviceRecordORM.record_date <= date_to)
        result = await self.session.execute(
            select(ScaleDeviceRecordORM)
            .where(and_(*conds))
            .order_by(ScaleDeviceRecordORM.record_date, ScaleDeviceRecordORM.device_record_id)
        )
        return [self._to_domain(r) for r in result.scalars().all()]

    @staticmethod
    def _production_alive():
        """The record's production exists and is not deleted (SQL condition)."""
        return (
            select(MilkProductionORM.id)
            .where(
                MilkProductionORM.id == ScaleDeviceRecordORM.milk_production_id,
                MilkProductionORM.deleted_at.is_(None),
            )
            .exists()
        )

    async def release_production(self, tenant_id: UUID, production_id: UUID) -> int:
        """Send the records imported into a (deleted) production back to pending."""
        result = await self.session.execute(
            update(ScaleDeviceRecordORM)
            .where(
                ScaleDeviceRecordORM.tenant_id == tenant_id,
                ScaleDeviceRecordORM.milk_production_id == production_id,
            )
            .values(
                status="pending",
                milk_production_id=None,
                matched_animal_id=None,
                status_reason=None,
            )
        )
        return result.rowcount or 0

    async def list_by_production(
        self, tenant_id: UUID, production_id: UUID
    ) -> list[ScaleDeviceRecord]:
        result = await self.session.execute(
            select(ScaleDeviceRecordORM).where(
                ScaleDeviceRecordORM.tenant_id == tenant_id,
                ScaleDeviceRecordORM.milk_production_id == production_id,
                ScaleDeviceRecordORM.status == "imported",
            )
        )
        return [self._to_domain(r) for r in result.scalars().all()]

    async def update_status(
        self,
        tenant_id: UUID,
        record_id: UUID,
        status: str,
        matched_animal_id: UUID | None = None,
        milk_production_id: UUID | None = None,
        status_reason: str | None = None,
    ) -> ScaleDeviceRecord | None:
        """Set the import outcome. The links and reason are written as given."""
        data: dict = {
            "status": status,
            "matched_animal_id": matched_animal_id,
            "milk_production_id": milk_production_id,
            "status_reason": status_reason,
        }
        stmt = (
            update(ScaleDeviceRecordORM)
            .where(
                ScaleDeviceRecordORM.tenant_id == tenant_id,
                ScaleDeviceRecordORM.id == record_id,
            )
            .values(**data)
            .returning(ScaleDeviceRecordORM)
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None
