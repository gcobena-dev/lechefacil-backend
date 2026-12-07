from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from src.application.errors import NotFound
from src.application.interfaces.unit_of_work import UnitOfWork


async def execute(
    uow: UnitOfWork,
    tenant_id: UUID,
    record_id: UUID,
    animal_id: UUID | None = None,
) -> None:
    """Soft delete a health record."""

    record = await uow.health_records.get(tenant_id, record_id)
    if not record or (animal_id is not None and record.animal_id != animal_id):
        raise NotFound("Health record not found")

    record.deleted_at = datetime.now(UTC)
    await uow.health_records.delete(record)
