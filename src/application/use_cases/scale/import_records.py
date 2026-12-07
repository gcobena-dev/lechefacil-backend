"""Turn scale weighings into milk productions.

Each weighing carries the code typed on the scale (`codigo`), the weight, the
scale's date (DD/MM/YYYY) and time, and its shift. Importing:

1. picks the records: the given `record_ids`, else every pending record of the
   device (in `date_from`..`date_to` when given); records with a manual
   mapping are always included, rejected ones too, so they can be retried;
2. finds the animal: the manual mapping, else the animal whose tag equals the
   code (case and surrounding spaces ignored), as the app's wizard did;
3. groups the weighings of the same animal, day and shift and adds them up
   (an animal weighed in two buckets is one milking);
4. creates one production per group (`client_request_id` = id of the group's
   first record, so a retried import does not create it twice; a fresh id
   when a deleted production already took it), or adds the weighings to the
   production a previous import created for that milking;
5. marks every record `imported` (with its production) or `rejected` (with
   the reason).

When the scale later resends a corrected weight of an imported record,
`refresh_production_from_records` recomputes that production. Deleting a
production sends its records back to pending; an `imported` record whose
production is deleted is treated as pending too (older deletions).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from src.application.errors import NotFound, ValidationError
from src.application.interfaces.unit_of_work import UnitOfWork
from src.application.services.milk_pricing import (
    get_or_create_tenant_config,
    resolve_milk_price,
)
from src.application.services.milk_productions import (
    ensure_milkable_animal,
    shift_datetime,
    to_liters,
)
from src.application.use_cases.animals import auto_link_production_to_lactation
from src.domain.models.milk_production import MilkProduction
from src.domain.models.scale_device_record import (
    INVALID_CLOCK_REASON,
    ScaleDeviceRecord,
    plausible_scale_day,
)
from src.utils.datetime_tz import local_date

#: The scale weighs in kilograms.
SCALE_UNIT = "kg"


@dataclass(slots=True)
class ImportScaleRecordsInput:
    device_id: UUID
    record_ids: list[UUID] | None = None
    #: record_id -> animal_id, for codes that match no tag (or a wrong one).
    mappings: dict[UUID, UUID] = field(default_factory=dict)
    date_from: date | None = None
    date_to: date | None = None
    recorded_by: UUID | None = None


@dataclass(slots=True)
class ImportedRecordResult:
    record_id: UUID
    device_record_id: int
    codigo: str
    status: str  # imported | rejected | skipped
    reason: str | None = None
    animal_id: UUID | None = None
    milk_production_id: UUID | None = None
    date: date | None = None
    shift: str | None = None


@dataclass(slots=True)
class ImportScaleRecordsOutput:
    items: list[ImportedRecordResult] = field(default_factory=list)
    productions_created: int = 0
    productions_updated: int = 0

    def count(self, status: str) -> int:
        return sum(1 for i in self.items if i.status == status)


def normalize_code(value: str | None) -> str:
    return (value or "").strip().lower()


def match_records(
    records: list[ScaleDeviceRecord],
    tag_index: dict[str, UUID],
    mappings: dict[UUID, UUID],
) -> tuple[dict[tuple[UUID, date, str], list[ScaleDeviceRecord]], list[tuple]]:
    """Group records by (animal, day, shift); return the groups and the rejects.

    Rejects are (record, reason) pairs. Pure function: no I/O.
    """
    groups: dict[tuple[UUID, date, str], list[ScaleDeviceRecord]] = defaultdict(list)
    rejected: list[tuple[ScaleDeviceRecord, str]] = []
    for record in records:
        day = record.day
        if day is None:
            rejected.append((record, f"Fecha inválida: {record.fecha}"))
            continue
        received = local_date(record.created_at) if record.created_at else None
        if not plausible_scale_day(day, received):
            rejected.append((record, f"{INVALID_CLOCK_REASON}: {record.fecha}"))
            continue
        if record.peso is None or Decimal(record.peso) <= 0:
            rejected.append((record, "Peso no válido"))
            continue
        animal_id = mappings.get(record.id) or tag_index.get(normalize_code(record.codigo))
        if animal_id is None:
            rejected.append((record, f"El código {record.codigo} no coincide con ningún arete"))
            continue
        groups[(animal_id, day, record.shift)].append(record)
    return groups, rejected


async def _tag_index(uow: UnitOfWork, tenant_id: UUID) -> dict[str, UUID]:
    animals = await uow.animals.list(tenant_id, limit=None)
    if isinstance(animals, tuple):
        animals = animals[0]
    # Every animal: a code that is a bull's or a sold cow's tag is rejected with
    # that reason (by ensure_milkable_animal) rather than as "no match".
    return {normalize_code(a.tag): a.id for a in animals if a.tag}


async def refresh_production_from_records(
    uow: UnitOfWork, tenant_id: UUID, production_id: UUID
) -> bool:
    """Recompute a scale-made production from the weighings linked to it."""
    production = await uow.milk_productions.get(tenant_id, production_id)
    if production is None:
        return False
    records = await uow.scale_device_records.list_by_production(tenant_id, production_id)
    if not records:
        return False
    quantity = sum((Decimal(r.peso) for r in records), Decimal("0"))
    volume_l, _ = to_liters(production.input_unit, quantity, Decimal(production.density))
    updates: dict = {"input_quantity": quantity, "volume_l": volume_l}
    if production.price_snapshot is not None:
        updates["amount"] = (volume_l * Decimal(production.price_snapshot)).quantize(
            Decimal("0.01")
        )
    await uow.milk_productions.update(tenant_id, production_id, updates)
    return True


async def execute(
    uow: UnitOfWork, tenant_id: UUID, payload: ImportScaleRecordsInput
) -> ImportScaleRecordsOutput:
    device = await uow.scale_devices.get(tenant_id, payload.device_id)
    if device is None:
        raise NotFound("Scale device not found")
    if payload.date_from and payload.date_to and payload.date_from > payload.date_to:
        raise ValidationError("date_from must not be after date_to")

    records_repo = uow.scale_device_records
    out = ImportScaleRecordsOutput()

    if payload.record_ids:
        candidates = await records_repo.get_many(tenant_id, device.id, payload.record_ids)
    else:
        candidates = await records_repo.list_for_import(
            tenant_id, device.id, date_from=payload.date_from, date_to=payload.date_to
        )
    by_id = {r.id: r for r in candidates}
    # Records with a manual mapping are retried even when they were rejected.
    missing = [rid for rid in payload.mappings if rid not in by_id]
    for record in await records_repo.get_many(tenant_id, device.id, missing):
        by_id[record.id] = record

    # An "imported" record whose production was deleted since is pending again.
    alive: dict[UUID, bool] = {}
    for pid in {r.milk_production_id for r in by_id.values() if r.status == "imported"}:
        production = await uow.milk_productions.get(tenant_id, pid) if pid else None
        alive[pid] = production is not None

    to_import: list[ScaleDeviceRecord] = []
    for record in by_id.values():
        if record.status == "imported" and alive.get(record.milk_production_id):
            out.items.append(
                ImportedRecordResult(
                    record_id=record.id,
                    device_record_id=record.device_record_id,
                    codigo=record.codigo,
                    status="skipped",
                    reason="already_imported",
                    animal_id=record.matched_animal_id,
                    milk_production_id=record.milk_production_id,
                    date=record.day,
                    shift=record.shift,
                )
            )
        else:
            to_import.append(record)
    to_import.sort(key=lambda r: (r.day or date.min, r.device_record_id))

    groups, rejected = match_records(to_import, await _tag_index(uow, tenant_id), payload.mappings)

    async def reject(record: ScaleDeviceRecord, reason: str, animal_id: UUID | None = None):
        await records_repo.update_status(
            tenant_id, record.id, "rejected", matched_animal_id=animal_id, status_reason=reason
        )
        out.items.append(
            ImportedRecordResult(
                record_id=record.id,
                device_record_id=record.device_record_id,
                codigo=record.codigo,
                status="rejected",
                reason=reason,
                animal_id=animal_id,
                date=record.day,
                shift=record.shift,
            )
        )

    for record, reason in rejected:
        await reject(record, reason)

    if not groups:
        return out

    cfg = await get_or_create_tenant_config(uow, tenant_id)
    density = cfg.default_density
    valid_animals: dict[UUID, str | None] = {}

    for (animal_id, day, shift), records in groups.items():
        if animal_id not in valid_animals:
            try:
                await ensure_milkable_animal(uow, tenant_id, animal_id)
                valid_animals[animal_id] = None
            except (NotFound, ValidationError) as exc:
                valid_animals[animal_id] = exc.message
        if valid_animals[animal_id]:
            for record in records:
                await reject(record, valid_animals[animal_id], animal_id)
            continue

        first = records[0]
        production = await uow.milk_productions.get_by_client_request_id(tenant_id, first.id)
        # A deleted production may still own that id (the unique index covers
        # deleted rows): the new one then gets a fresh id.
        client_request_id = first.id
        if production is None and await uow.milk_productions.get_by_client_request_id(
            tenant_id, first.id, include_deleted=True
        ):
            client_request_id = uuid4()
        created = False
        if production is None:
            same = await uow.milk_productions.list(
                tenant_id, date_from=day, date_to=day, animal_id=animal_id
            )
            production = next((p for p in same if p.shift == shift), None)
            if production is not None:
                previous = await records_repo.list_by_production(tenant_id, production.id)
                if not previous:
                    # Registered by hand: the scale must not overwrite it.
                    for record in records:
                        await reject(
                            record,
                            "Ya existe un registro de leche de este animal en ese día y turno",
                            animal_id,
                        )
                    continue
        if production is None:
            dt = shift_datetime(day, shift)
            quantity = sum((Decimal(r.peso) for r in records), Decimal("0"))
            volume_l, _ = to_liters(SCALE_UNIT, quantity, density)
            price = await resolve_milk_price(uow, tenant_id, day, cfg.default_buyer_id, cfg)
            production = await uow.milk_productions.add(
                MilkProduction.create(
                    tenant_id=tenant_id,
                    animal_id=animal_id,
                    buyer_id=cfg.default_buyer_id,
                    lactation_id=await auto_link_production_to_lactation.execute(
                        uow, tenant_id, animal_id, dt
                    ),
                    date_time=dt,
                    shift=shift,
                    input_unit=SCALE_UNIT,
                    input_quantity=quantity,
                    density=density,
                    volume_l=volume_l,
                    price_snapshot=price.price_per_l,
                    currency=price.currency,
                    amount=price.amount_for(volume_l),
                    notes=f"Balanza: {device.name}",
                    client_request_id=client_request_id,
                    recorded_by=payload.recorded_by,
                )
            )
            created = True
            out.productions_created += 1

        for record in records:
            await records_repo.update_status(
                tenant_id,
                record.id,
                "imported",
                matched_animal_id=animal_id,
                milk_production_id=production.id,
            )
            out.items.append(
                ImportedRecordResult(
                    record_id=record.id,
                    device_record_id=record.device_record_id,
                    codigo=record.codigo,
                    status="imported",
                    animal_id=animal_id,
                    milk_production_id=production.id,
                    date=day,
                    shift=shift,
                )
            )
        if not created:
            # Weighings added to a production an earlier import made.
            await refresh_production_from_records(uow, tenant_id, production.id)
            out.productions_updated += 1

    return out
