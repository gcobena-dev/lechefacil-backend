from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.models.health_record import HealthRecord
from src.infrastructure.db.orm.health_record import HealthRecordORM
from src.utils.datetime_tz import DEFAULT_TZ, local_date, local_today


def day_end_utc(on_date: date) -> datetime:
    """First instant after `on_date` in Ecuador, in UTC."""
    return datetime.combine(on_date + timedelta(days=1), time(0), tzinfo=DEFAULT_TZ).astimezone(UTC)


def day_start_utc(on_date: date) -> datetime:
    """First instant of `on_date` in Ecuador, in UTC."""
    return datetime.combine(on_date, time(0), tzinfo=DEFAULT_TZ).astimezone(UTC)


def active_withdrawal_clause(on_date: date):
    """SQL condition: this health record keeps its animal in milk withdrawal.

    An animal is in withdrawal on day D when one of its (not deleted) records
    has `withdrawal_until >= D` and happened on or before D. Computed live on
    every read; nothing is copied onto the animal.
    """
    return (
        HealthRecordORM.deleted_at.is_(None)
        & HealthRecordORM.withdrawal_until.is_not(None)
        & (HealthRecordORM.withdrawal_until >= on_date)
        & (HealthRecordORM.occurred_at < day_end_utc(on_date))
    )


class HealthRecordsSQLAlchemyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _to_domain(self, orm: HealthRecordORM) -> HealthRecord:
        return HealthRecord(
            id=orm.id,
            tenant_id=orm.tenant_id,
            animal_id=orm.animal_id,
            event_type=orm.event_type,
            occurred_at=orm.occurred_at,
            veterinarian=orm.veterinarian,
            cost=orm.cost,
            notes=orm.notes,
            vaccine_name=orm.vaccine_name,
            next_dose_date=orm.next_dose_date,
            medication=orm.medication,
            duration_days=orm.duration_days,
            withdrawal_days=orm.withdrawal_days,
            meat_withdrawal_days=orm.meat_withdrawal_days,
            withdrawal_until=orm.withdrawal_until,
            protocol_id=orm.protocol_id,
            deleted_at=orm.deleted_at,
            recorded_by=orm.recorded_by,
            created_at=orm.created_at,
            updated_at=orm.updated_at,
            version=orm.version,
        )

    def _to_orm(self, record: HealthRecord) -> HealthRecordORM:
        return HealthRecordORM(
            id=record.id,
            tenant_id=record.tenant_id,
            animal_id=record.animal_id,
            event_type=record.event_type,
            occurred_at=record.occurred_at,
            veterinarian=record.veterinarian,
            cost=record.cost,
            notes=record.notes,
            vaccine_name=record.vaccine_name,
            next_dose_date=record.next_dose_date,
            medication=record.medication,
            duration_days=record.duration_days,
            withdrawal_days=record.withdrawal_days,
            meat_withdrawal_days=record.meat_withdrawal_days,
            withdrawal_until=record.withdrawal_until,
            protocol_id=record.protocol_id,
            deleted_at=record.deleted_at,
            recorded_by=record.recorded_by,
            created_at=record.created_at,
            updated_at=record.updated_at,
            version=record.version,
        )

    async def add(self, record: HealthRecord) -> HealthRecord:
        orm = self._to_orm(record)
        self.session.add(orm)
        await self.session.flush()
        return self._to_domain(orm)

    async def update(self, record: HealthRecord) -> HealthRecord:
        orm = await self.session.get(HealthRecordORM, record.id)
        if not orm:
            raise ValueError(f"HealthRecord {record.id} not found")

        orm.event_type = record.event_type
        orm.occurred_at = record.occurred_at
        orm.veterinarian = record.veterinarian
        orm.cost = record.cost
        orm.notes = record.notes
        orm.vaccine_name = record.vaccine_name
        orm.next_dose_date = record.next_dose_date
        orm.medication = record.medication
        orm.duration_days = record.duration_days
        orm.withdrawal_days = record.withdrawal_days
        orm.meat_withdrawal_days = record.meat_withdrawal_days
        orm.withdrawal_until = record.withdrawal_until
        orm.protocol_id = record.protocol_id
        orm.updated_at = record.updated_at
        orm.version = record.version

        await self.session.flush()
        return self._to_domain(orm)

    async def get(self, tenant_id: UUID, record_id: UUID) -> HealthRecord | None:
        stmt = (
            select(HealthRecordORM)
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(HealthRecordORM.id == record_id)
            .where(HealthRecordORM.deleted_at.is_(None))
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def list_by_animal(
        self, tenant_id: UUID, animal_id: UUID, limit: int | None = None, offset: int = 0
    ) -> list[HealthRecord]:
        stmt = (
            select(HealthRecordORM)
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(HealthRecordORM.animal_id == animal_id)
            .where(HealthRecordORM.deleted_at.is_(None))
            .order_by(HealthRecordORM.occurred_at.desc())
            .offset(offset)
        )
        if limit is not None:
            stmt = stmt.limit(limit)

        result = await self.session.execute(stmt)
        return [self._to_domain(orm) for orm in result.scalars().all()]

    async def count_by_animal(self, tenant_id: UUID, animal_id: UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(HealthRecordORM)
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(HealthRecordORM.animal_id == animal_id)
            .where(HealthRecordORM.deleted_at.is_(None))
        )
        result = await self.session.execute(stmt)
        count = result.scalar_one()
        return int(count or 0)

    async def delete(self, record: HealthRecord) -> None:
        """Soft delete"""
        orm = await self.session.get(HealthRecordORM, record.id)
        if orm:
            orm.deleted_at = record.deleted_at

    async def get_upcoming_vaccinations(
        self,
        tenant_id: UUID,
        days_ahead: int = 7,
        on_date: date | None = None,
        days_back: int = 0,
    ) -> list[HealthRecord]:
        """Vaccinations whose next dose falls in `on_date - days_back`..`on_date + days_ahead`.

        `days_back` > 0 also returns overdue doses (due before `on_date`).
        """
        from datetime import timedelta

        today = on_date or local_today()
        future_date = today + timedelta(days=days_ahead)
        since = today - timedelta(days=max(days_back, 0))

        stmt = (
            select(HealthRecordORM)
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(HealthRecordORM.event_type == "VACCINATION")
            .where(HealthRecordORM.next_dose_date.is_not(None))
            .where(HealthRecordORM.next_dose_date >= since)
            .where(HealthRecordORM.next_dose_date <= future_date)
            .where(HealthRecordORM.deleted_at.is_(None))
            .order_by(HealthRecordORM.next_dose_date)
        )
        result = await self.session.execute(stmt)
        return [self._to_domain(orm) for orm in result.scalars().all()]

    async def list_meat_withdrawals(self, tenant_id: UUID, animal_ids: list[UUID]):
        """Records of these animals that carry a meat withdrawal (its end is
        computed live from each record)."""
        if not animal_ids:
            return []
        stmt = (
            select(HealthRecordORM)
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(HealthRecordORM.deleted_at.is_(None))
            .where(HealthRecordORM.animal_id.in_(animal_ids))
            .where(HealthRecordORM.meat_withdrawal_days > 0)
        )
        return [self._to_domain(o) for o in (await self.session.execute(stmt)).scalars().all()]

    async def get_active_withdrawals(
        self, tenant_id: UUID, on_date: date | None = None
    ) -> list[HealthRecord]:
        """Records keeping an animal in milk withdrawal on `on_date` (today)."""
        on_date = on_date or local_today()

        stmt = (
            select(HealthRecordORM)
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(active_withdrawal_clause(on_date))
            .order_by(HealthRecordORM.withdrawal_until)
        )
        result = await self.session.execute(stmt)
        return [self._to_domain(orm) for orm in result.scalars().all()]

    async def withdrawals_by_animal(
        self,
        tenant_id: UUID,
        on_date: date | None = None,
        animal_ids: list[UUID] | None = None,
    ) -> dict[UUID, date]:
        """{animal_id: last withdrawal day} for animals in withdrawal on `on_date`."""
        on_date = on_date or local_today()
        if animal_ids is not None and not animal_ids:
            return {}
        stmt = (
            select(HealthRecordORM.animal_id, func.max(HealthRecordORM.withdrawal_until))
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(active_withdrawal_clause(on_date))
            .group_by(HealthRecordORM.animal_id)
        )
        if animal_ids is not None:
            stmt = stmt.where(HealthRecordORM.animal_id.in_(animal_ids))
        result = await self.session.execute(stmt)
        return {row[0]: row[1] for row in result.all()}

    async def withdrawal_spans(
        self,
        tenant_id: UUID,
        date_from: date,
        date_to: date,
        animal_ids: list[UUID] | None = None,
    ) -> list[tuple[UUID, datetime, date]]:
        """(animal_id, occurred_at, withdrawal_until) of withdrawals touching the range."""
        if animal_ids is not None and not animal_ids:
            return []
        stmt = (
            select(
                HealthRecordORM.animal_id,
                HealthRecordORM.occurred_at,
                HealthRecordORM.withdrawal_until,
            )
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(HealthRecordORM.deleted_at.is_(None))
            .where(HealthRecordORM.withdrawal_until.is_not(None))
            .where(HealthRecordORM.withdrawal_until >= date_from)
            .where(HealthRecordORM.occurred_at < day_end_utc(date_to))
        )
        if animal_ids is not None:
            stmt = stmt.where(HealthRecordORM.animal_id.in_(list(set(animal_ids))))
        return [tuple(r) for r in (await self.session.execute(stmt)).all()]

    async def get_ongoing_treatments(
        self, tenant_id: UUID, on_date: date | None = None
    ) -> list[HealthRecord]:
        """TREATMENT records whose treatment (start + duration_days) covers `on_date`."""
        on_date = on_date or local_today()
        stmt = (
            select(HealthRecordORM)
            .where(HealthRecordORM.tenant_id == tenant_id)
            .where(HealthRecordORM.deleted_at.is_(None))
            .where(HealthRecordORM.event_type == "TREATMENT")
            .where(HealthRecordORM.occurred_at < day_end_utc(on_date))
            # Only the last 365 days can still be running; the exact end is
            # checked in Python, where the Ecuador day of the event is known.
            .where(HealthRecordORM.occurred_at >= day_start_utc(on_date - timedelta(days=365)))
            .order_by(HealthRecordORM.occurred_at.desc())
        )
        result = await self.session.execute(stmt)
        records = [self._to_domain(orm) for orm in result.scalars().all()]
        return [
            r
            for r in records
            if local_date(r.occurred_at) + timedelta(days=max((r.duration_days or 1) - 1, 0))
            >= on_date
        ]

    async def list_for_tenant(
        self,
        tenant_id: UUID,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        event_type: str | None = None,
        animal_id: UUID | None = None,
        in_withdrawal_on: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[HealthRecord], int]:
        """Health records of the whole herd, newest first, with the total count."""
        conds = [HealthRecordORM.tenant_id == tenant_id, HealthRecordORM.deleted_at.is_(None)]
        if date_from:
            conds.append(HealthRecordORM.occurred_at >= day_start_utc(date_from))
        if date_to:
            conds.append(HealthRecordORM.occurred_at < day_end_utc(date_to))
        if event_type:
            conds.append(HealthRecordORM.event_type == event_type)
        if animal_id:
            conds.append(HealthRecordORM.animal_id == animal_id)
        if in_withdrawal_on:
            conds.append(active_withdrawal_clause(in_withdrawal_on))
        total = (
            await self.session.execute(
                select(func.count()).select_from(HealthRecordORM).where(*conds)
            )
        ).scalar_one()
        stmt = (
            select(HealthRecordORM)
            .where(*conds)
            .order_by(HealthRecordORM.occurred_at.desc(), HealthRecordORM.id)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return [self._to_domain(orm) for orm in result.scalars().all()], int(total or 0)
