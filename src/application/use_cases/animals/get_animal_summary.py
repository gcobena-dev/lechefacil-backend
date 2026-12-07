"""The "cow card": reproductive and health status of one animal, all live."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from src.application.errors import NotFound
from src.application.services.herd_status import AnimalHerdStatus, load_herd_status
from src.application.services.udder_health import load_udder_status


@dataclass(slots=True)
class AnimalSummary:
    animal_id: UUID
    date: date
    herd: AnimalHerdStatus
    withdrawal_until: date | None
    udder_status: str | None
    last_udder_test_on: date | None
    last_weight: float | None = None  # kg, latest weighing on or before `date`
    last_weight_date: date | None = None
    adg_last_kg_day: float | None = None


async def execute(uow, tenant_id: UUID, animal_id: UUID, on_date: date) -> AnimalSummary:
    animal = await uow.animals.get(tenant_id, animal_id)
    if not animal:
        raise NotFound("Animal not found")
    herd = (await load_herd_status(uow, tenant_id, [animal], on_date))[animal.id]
    withdrawals = await uow.health_records.withdrawals_by_animal(
        tenant_id, on_date, animal_ids=[animal.id]
    )
    udder = (await load_udder_status(uow, tenant_id, animal_ids=[animal.id], on_date=on_date)).get(
        animal.id
    )
    from src.application.services.weights import weight_stats

    weights = weight_stats(
        await uow.animal_weights.list(tenant_id, animal_ids=[animal.id]), on_date
    )
    return AnimalSummary(
        animal_id=animal.id,
        date=on_date,
        herd=herd,
        withdrawal_until=withdrawals.get(animal.id),
        udder_status=udder.classification if udder else None,
        last_udder_test_on=udder.last_test.tested_on if udder else None,
        last_weight=weights.last_weight_kg,
        last_weight_date=weights.last.date if weights.last else None,
        adg_last_kg_day=weights.adg_last,
    )
