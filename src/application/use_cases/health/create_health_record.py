from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from src.application.errors import NotFound
from src.application.interfaces.unit_of_work import UnitOfWork
from src.domain.models.health_record import HealthRecord, compute_withdrawal_until


@dataclass
class CreateHealthRecordInput:
    animal_id: UUID
    event_type: str
    occurred_at: datetime
    veterinarian: str | None = None
    cost: Decimal | None = None
    notes: str | None = None
    vaccine_name: str | None = None
    next_dose_date: date | None = None
    medication: str | None = None
    duration_days: int | None = None
    withdrawal_days: int | None = None
    recorded_by: UUID | None = None


@dataclass
class CreateHealthRecordOutput:
    health_record: HealthRecord


async def execute(
    uow: UnitOfWork,
    tenant_id: UUID,
    payload: CreateHealthRecordInput,
) -> CreateHealthRecordOutput:
    """Create a health record.

    The milk withdrawal is not copied onto the animal: `withdrawal_until` is
    derived from this record's own fields and whether an animal is in
    withdrawal is computed live from its records whenever it is asked.
    """
    animal = await uow.animals.get(tenant_id, payload.animal_id)
    if not animal:
        raise NotFound(f"Animal {payload.animal_id} not found")

    record = HealthRecord.create(
        tenant_id=tenant_id,
        animal_id=payload.animal_id,
        event_type=payload.event_type,
        occurred_at=payload.occurred_at,
        veterinarian=payload.veterinarian,
        cost=payload.cost,
        notes=payload.notes,
        vaccine_name=payload.vaccine_name,
        next_dose_date=payload.next_dose_date,
        medication=payload.medication,
        duration_days=payload.duration_days,
        withdrawal_days=payload.withdrawal_days,
        withdrawal_until=compute_withdrawal_until(
            payload.occurred_at, payload.duration_days, payload.withdrawal_days
        ),
        recorded_by=payload.recorded_by,
    )

    created = await uow.health_records.add(record)
    return CreateHealthRecordOutput(health_record=created)
