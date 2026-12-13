from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from src.application.errors import NotFound
from src.application.interfaces.unit_of_work import UnitOfWork
from src.application.patching import resolve_patch
from src.application.use_cases.health.create_health_record import ensure_protocol
from src.domain.models.health_record import HealthRecord

#: Columns that may be blanked out. `occurred_at` is NOT NULL, so it is absent.
CLEARABLE_FIELDS = frozenset(
    {
        "veterinarian",
        "cost",
        "notes",
        "vaccine_name",
        "next_dose_date",
        "medication",
        "duration_days",
        "withdrawal_days",
        "meat_withdrawal_days",
        "protocol_id",
    }
)

PATCHABLE_FIELDS = ("occurred_at", *sorted(CLEARABLE_FIELDS))


@dataclass
class UpdateHealthRecordInput:
    record_id: UUID
    animal_id: UUID | None = None
    occurred_at: datetime | None = None
    veterinarian: str | None = None
    cost: Decimal | None = None
    notes: str | None = None
    vaccine_name: str | None = None
    next_dose_date: date | None = None
    medication: str | None = None
    duration_days: int | None = None
    withdrawal_days: int | None = None
    meat_withdrawal_days: int | None = None
    protocol_id: UUID | None = None
    #: Field names the client actually sent. Without it a `null` meaning "clear
    #: this" is indistinguishable from a field that was simply left out.
    fields_set: frozenset[str] = frozenset()


async def execute(
    uow: UnitOfWork,
    tenant_id: UUID,
    payload: UpdateHealthRecordInput,
) -> HealthRecord:
    """Update a health record."""

    record = await uow.health_records.get(tenant_id, payload.record_id)
    if not record or (payload.animal_id is not None and record.animal_id != payload.animal_id):
        raise NotFound("Health record not found")

    # Only what the client sent, nulls included so a field can be cleared.
    patch = resolve_patch(
        payload,
        PATCHABLE_FIELDS,
        sent=payload.fields_set,
        nullable=CLEARABLE_FIELDS,
    )
    if patch.get("protocol_id") is not None:
        await ensure_protocol(uow, tenant_id, patch["protocol_id"])
    for name, value in patch.items():
        setattr(record, name, value)

    # The withdrawal end is derived from the record's own date, treatment length
    # and withdrawal days, so any of them changing moves it.
    if {"occurred_at", "duration_days", "withdrawal_days"} & patch.keys():
        record.recompute_withdrawal()

    record.bump_version()
    return await uow.health_records.update(record)
