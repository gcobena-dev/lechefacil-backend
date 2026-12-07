"""Register the same health event for many animals at once (one transaction)."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from src.application.errors import NotFound, ValidationError
from src.application.interfaces.unit_of_work import UnitOfWork
from src.application.use_cases.health.create_health_record import (
    CreateHealthRecordInput,
    build_record,
    ensure_protocol,
)
from src.domain.models.animal_status import INACTIVE_STATUS_CODES
from src.domain.models.health_record import HealthRecord

MAX_BULK_ANIMALS = 1000


@dataclass
class BulkHealthRecordsInput:
    #: The event fields; its `animal_id` is ignored.
    event: CreateHealthRecordInput
    animal_ids: list[UUID] = field(default_factory=list)
    lot_id: UUID | None = None


async def execute(
    uow: UnitOfWork, tenant_id: UUID, payload: BulkHealthRecordsInput
) -> list[HealthRecord]:
    """Create one record per animal of `animal_ids` plus the active animals of `lot_id`.

    Every animal must exist in the tenant and still be in the herd; otherwise
    nothing is created (422 with `details.invalid_animals`).
    """
    if not payload.animal_ids and payload.lot_id is None:
        raise ValidationError("Give animal_ids or lot_id")
    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    inactive = {s.id for s in statuses if s.code in INACTIVE_STATUS_CODES}

    ids: list[UUID] = list(dict.fromkeys(payload.animal_ids))
    if payload.lot_id is not None:
        if not await uow.lots.get(tenant_id, payload.lot_id):
            raise NotFound("Lot not found")
        lot_animals = await uow.animals.list(tenant_id, is_active=True, lot_ids=[payload.lot_id])
        for a in lot_animals:
            if a.disposition_at is None and a.id not in ids:
                ids.append(a.id)
    if not ids:
        raise ValidationError("The lot has no active animals")
    if len(ids) > MAX_BULK_ANIMALS:
        raise ValidationError(f"At most {MAX_BULK_ANIMALS} animals per request")

    animals = await uow.animals.get_many(tenant_id, ids)
    invalid = []
    for aid in ids:
        animal = animals.get(aid)
        if animal is None:
            invalid.append({"animal_id": str(aid), "message": "not_found"})
        elif animal.disposition_at is not None or animal.status_id in inactive:
            invalid.append({"animal_id": str(aid), "message": "inactive"})
    if invalid:
        raise ValidationError(
            "Algunos animales no existen o están de baja", details={"invalid_animals": invalid}
        )
    if payload.event.protocol_id is not None:
        await ensure_protocol(uow, tenant_id, payload.event.protocol_id)

    return [
        await uow.health_records.add(build_record(tenant_id, aid, payload.event)) for aid in ids
    ]
