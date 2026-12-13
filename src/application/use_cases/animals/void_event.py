"""Void (annul) the last event of an animal and undo what it changed.

Only the animal's most recent event that is not voided yet can be voided, so
every revert starts from the state that event left behind. The event stays on
the timeline marked as voided (`voided_at`, `void_reason`, `voided_by`).

What is undone, by type:

- CALVING: the lactation it opened is removed (its productions go back to the
  lactation it had closed, which is reopened); the services it settled get
  their previous state back; the calf it created is removed only when nothing
  has been recorded for it yet; status and lot go back to what they were.
- DRY_OFF: the lactation it closed is reopened; the status goes back.
- SALE / DEATH / CULL: the animal is active again (status and disposition
  restored) and the lactation the event closed is reopened.
- ABORTION: the service it marked LOST is CONFIRMED again; the status goes back.
- BIRTH: the calf is removed when nothing has been recorded for it.
- SERVICE / EMBRYO_TRANSFER: the insemination behind it is deleted and its
  straws go back to the semen inventory.

Events registered before `effects` existed are reverted from what can still be
inferred (lactation linked by `calving_event_id`, services linked to the event,
lactation closed on the event day).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID

from src.application.errors import NotFound, PermissionDenied, ValidationError
from src.application.interfaces.unit_of_work import UnitOfWork
from src.domain.models.animal import Animal
from src.domain.models.animal_event import AnimalEvent, AnimalEventType
from src.domain.models.insemination import PregnancyStatus
from src.domain.models.lactation import Lactation
from src.domain.value_objects.owner_type import OwnerType
from src.domain.value_objects.role import Role
from src.utils.datetime_tz import local_date

CALF_EVENTS = {AnimalEventType.CALVING.value, AnimalEventType.BIRTH.value}
DISPOSITION_EVENTS = {
    AnimalEventType.SALE.value,
    AnimalEventType.DEATH.value,
    AnimalEventType.CULL.value,
}
SERVICE_EVENTS = {AnimalEventType.SERVICE.value, AnimalEventType.EMBRYO_TRANSFER.value}


@dataclass(slots=True)
class VoidEventInput:
    animal_id: UUID
    event_id: UUID
    reason: str


@dataclass(slots=True)
class VoidEventOutput:
    event: AnimalEvent
    #: Short codes of what was undone, e.g. "lactation_removed", "status_restored".
    reverted: list[str] = field(default_factory=list)
    new_status_id: UUID | None = None
    calf_removed: UUID | None = None
    #: Calf that was left in place because records exist for it.
    calf_kept: UUID | None = None


def ensure_can_void(role: Role) -> None:
    if not role.can_void_event():
        raise PermissionDenied("Role not allowed to void events")


def _uuid(value) -> UUID | None:
    return UUID(str(value)) if value else None


def _parse_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


async def _reopen(uow: UnitOfWork, lactation: Lactation) -> Lactation:
    current_open = await uow.lactations.get_open(lactation.tenant_id, lactation.animal_id)
    if current_open and current_open.id != lactation.id:
        raise ValidationError(
            f"No se puede reabrir la lactancia #{lactation.number}: "
            f"la lactancia #{current_open.number} está abierta"
        )
    lactation.status = "open"
    lactation.end_date = None
    lactation.bump_version()
    return await uow.lactations.update(lactation)


async def _closed_lactation(
    uow: UnitOfWork, tenant_id: UUID, animal_id: UUID, effects: dict, event_day: date
) -> Lactation | None:
    """The lactation the event closed: from its effects, else the one closed that day."""
    lactation_id = _uuid(effects.get("lactation_closed_id"))
    if lactation_id:
        return await uow.lactations.get(tenant_id, lactation_id)
    if effects:
        return None  # recorded effects and nothing was closed
    candidates = [
        lac
        for lac in await uow.lactations.list_by_animal(tenant_id, animal_id)
        if lac.status == "closed" and lac.end_date == event_day
    ]
    return max(candidates, key=lambda lac: lac.number, default=None)


async def _restore_status(
    uow: UnitOfWork,
    tenant_id: UUID,
    animal: Animal,
    effects: dict,
    fallback_code: str | None,
    extra: dict | None = None,
) -> UUID | None:
    if "previous_status_id" in effects:
        status_id = _uuid(effects.get("previous_status_id"))
    elif fallback_code:
        status = await uow.animal_statuses.get_by_code(tenant_id, fallback_code)
        status_id = status.id if status else animal.status_id
    else:
        status_id = animal.status_id
    data = {"status_id": status_id, "updated_at": datetime.now(UTC), **(extra or {})}
    updated = await uow.animals.update(
        tenant_id=tenant_id,
        animal_id=animal.id,
        data=data,
        expected_version=animal.version,
    )
    if updated is None:
        raise ValidationError("El animal cambió mientras se anulaba el evento; inténtalo de nuevo")
    return status_id


async def _calf_has_records(uow: UnitOfWork, tenant_id: UUID, calf_id: UUID) -> bool:
    if await uow.milk_productions.count_for_animal(tenant_id, calf_id):
        return True
    if await uow.health_records.count_by_animal(tenant_id, calf_id):
        return True
    if await uow.animal_events.count_by_animal(tenant_id, calf_id):
        return True
    if await uow.inseminations.list(tenant_id, animal_id=calf_id, limit=1):
        return True
    if await uow.lactations.list_by_animal(tenant_id, calf_id):
        return True
    if await uow.animals.count_offspring(tenant_id, calf_id):
        return True
    return bool(await uow.attachments.count_for_owner(tenant_id, OwnerType.ANIMAL, calf_id))


async def _remove_calf(
    uow: UnitOfWork, tenant_id: UUID, dam: Animal, event: AnimalEvent, out: VoidEventOutput
) -> None:
    effects = event.effects or {}
    calf_id = _uuid(effects.get("calf_id"))
    if calf_id is None and not effects:
        # Legacy event: the calf of this dam born that day, if exactly one.
        data = event.data or {}
        tag = (data.get("calf") or {}).get("tag") or data.get("calf_tag")
        if tag:
            calves, _ = await uow.animals.list(tenant_id, search=tag, limit=50, offset=0)
            matches = [
                a
                for a in calves
                if a.tag == tag
                and a.dam_id == dam.id
                and a.birth_date == local_date(event.occurred_at)
            ]
            calf_id = matches[0].id if len(matches) == 1 else None
    if calf_id is None:
        return
    calf = await uow.animals.get(tenant_id, calf_id)
    if calf is None:
        return
    if await _calf_has_records(uow, tenant_id, calf_id):
        out.calf_kept = calf_id
        out.reverted.append("calf_kept")
        return
    if await uow.animals.hard_delete_if_unreferenced(tenant_id, calf_id):
        out.calf_removed = calf_id
        out.reverted.append("calf_removed")
    else:
        out.calf_kept = calf_id
        out.reverted.append("calf_kept")


async def _restore_inseminations(
    uow: UnitOfWork, tenant_id: UUID, event: AnimalEvent, out: VoidEventOutput
) -> None:
    effects = event.effects or {}
    states = effects.get("inseminations")
    if states is not None:
        for state in states:
            insemination = await uow.inseminations.get(tenant_id, UUID(state["id"]))
            if insemination is None:
                continue
            insemination.pregnancy_status = state["pregnancy_status"]
            insemination.pregnancy_check_date = _parse_dt(state.get("pregnancy_check_date"))
            insemination.pregnancy_checked_by = state.get("pregnancy_checked_by")
            insemination.expected_calving_date = _parse_date(state.get("expected_calving_date"))
            insemination.calving_event_id = _uuid(state.get("calving_event_id"))
            insemination.bump_version()
            await uow.inseminations.update(insemination)
        if states:
            out.reverted.append("services_restored")
        return
    if effects:
        return
    # Legacy calving: unlink the services credited with it.
    if event.type == AnimalEventType.CALVING.value:
        records = await uow.inseminations.list(tenant_id, animal_id=event.animal_id)
        changed = False
        for insemination in records:
            if insemination.calving_event_id == event.id:
                insemination.calving_event_id = None
                insemination.bump_version()
                await uow.inseminations.update(insemination)
                changed = True
        if changed:
            out.reverted.append("services_restored")
    elif event.type == AnimalEventType.ABORTION.value:
        records = await uow.inseminations.list(
            tenant_id, animal_id=event.animal_id, pregnancy_status=PregnancyStatus.LOST.value
        )
        for insemination in records:
            if insemination.pregnancy_check_date == event.occurred_at:
                insemination.confirm_pregnancy(check_date=event.occurred_at)
                await uow.inseminations.update(insemination)
                out.reverted.append("services_restored")
                break


async def _void_calving(
    uow: UnitOfWork, tenant_id: UUID, animal: Animal, event: AnimalEvent, out: VoidEventOutput
) -> None:
    effects = event.effects or {}
    event_day = local_date(event.occurred_at)

    opened_id = _uuid(effects.get("lactation_opened_id"))
    lactations = await uow.lactations.list_by_animal(tenant_id, animal.id)
    opened = next(
        (
            lac
            for lac in lactations
            if (opened_id and lac.id == opened_id)
            or (not opened_id and lac.calving_event_id == event.id)
        ),
        None,
    )
    closed = await _closed_lactation(uow, tenant_id, animal.id, effects, event_day)

    if opened is not None:
        # Its productions go back to the lactation that was running before
        # (or to none, where the date ranges decide), then it is removed.
        await uow.milk_productions.relink_lactation(
            tenant_id, opened.id, closed.id if closed else None
        )
        await uow.lactations.delete(opened)
        out.reverted.append("lactation_removed")
    if closed is not None:
        await _reopen(uow, closed)
        out.reverted.append("lactation_reopened")

    await _restore_inseminations(uow, tenant_id, event, out)
    await _remove_calf(uow, tenant_id, animal, event, out)

    extra: dict = {}
    previous_lot = effects.get("previous_lot")
    if previous_lot is not None:
        extra = {
            "current_lot_id": _uuid(previous_lot.get("current_lot_id")),
            "lot": previous_lot.get("lot"),
        }
        out.reverted.append("lot_restored")
    # Legacy fallback: before calving she was pregnant (dry, or a heifer).
    has_prior = any(lac.id != (opened.id if opened else None) for lac in lactations)
    fallback = "LACTATING" if closed else ("PREGNANT_DRY" if has_prior else "PREGNANT_HEIFER")
    out.new_status_id = await _restore_status(uow, tenant_id, animal, effects, fallback, extra)
    out.reverted.append("status_restored")


async def _void_dry_off(
    uow: UnitOfWork, tenant_id: UUID, animal: Animal, event: AnimalEvent, out: VoidEventOutput
) -> None:
    effects = event.effects or {}
    closed = await _closed_lactation(
        uow, tenant_id, animal.id, effects, local_date(event.occurred_at)
    )
    if closed is not None:
        await _reopen(uow, closed)
        out.reverted.append("lactation_reopened")
    out.new_status_id = await _restore_status(uow, tenant_id, animal, effects, "LACTATING")
    out.reverted.append("status_restored")


async def _void_disposition(
    uow: UnitOfWork, tenant_id: UUID, animal: Animal, event: AnimalEvent, out: VoidEventOutput
) -> None:
    effects = event.effects or {}
    closed = await _closed_lactation(
        uow, tenant_id, animal.id, effects, local_date(event.occurred_at)
    )
    if closed is not None:
        await _reopen(uow, closed)
        out.reverted.append("lactation_reopened")
    previous = effects.get("previous_disposition") or {}
    extra = {
        "disposition_at": _parse_dt(previous.get("disposition_at")),
        "disposition_reason": previous.get("disposition_reason"),
    }
    fallback = "LACTATING" if closed else None
    out.new_status_id = await _restore_status(uow, tenant_id, animal, effects, fallback, extra)
    out.reverted.append("reactivated")


async def _void_abortion(
    uow: UnitOfWork, tenant_id: UUID, animal: Animal, event: AnimalEvent, out: VoidEventOutput
) -> None:
    from src.application.use_cases.animals.register_event import apply_pregnancy_status

    effects = event.effects or {}
    await _restore_inseminations(uow, tenant_id, event, out)
    if "previous_status_id" in effects:
        out.new_status_id = await _restore_status(uow, tenant_id, animal, effects, None)
    else:
        out.new_status_id = await apply_pregnancy_status(uow, tenant_id, animal, pregnant=True)
    out.reverted.append("status_restored")


async def _void_service(
    uow: UnitOfWork, tenant_id: UUID, event: AnimalEvent, out: VoidEventOutput
) -> None:
    by_event = await uow.inseminations.get_by_service_event_ids(tenant_id, [event.id])
    insemination = by_event.get(event.id)
    if insemination is None:
        return
    if insemination.pregnancy_status != PregnancyStatus.PENDING.value:
        raise ValidationError(
            "El servicio ya tiene un diagnóstico de preñez: corrígelo en Reproducción"
        )
    if insemination.semen_inventory_id and insemination.straw_count:
        stock = await uow.semen_inventory.get(tenant_id, insemination.semen_inventory_id)
        if stock is not None:
            stock.current_quantity += insemination.straw_count
            stock.bump_version()
            await uow.semen_inventory.update(stock)
            out.reverted.append("straws_returned")
    insemination.deleted_at = datetime.now(UTC)
    await uow.inseminations.delete(insemination)
    out.reverted.append("service_removed")


async def execute(
    uow: UnitOfWork,
    tenant_id: UUID,
    role: Role,
    actor_user_id: UUID,
    payload: VoidEventInput,
) -> VoidEventOutput:
    ensure_can_void(role)
    out = await void(uow, tenant_id, actor_user_id, payload)
    await uow.commit()
    return out


async def _remove_weighing(uow: UnitOfWork, tenant_id: UUID, event: AnimalEvent) -> None:
    """The weighing a WEANING event recorded (soft delete)."""
    weight_id = _uuid((event.effects or {}).get("weight_id"))
    if weight_id is None:
        return
    w = await uow.animal_weights.get(tenant_id, weight_id)
    if w is None or w.deleted_at is not None:
        return
    w.deleted_at = datetime.now(UTC)
    w.bump_version()
    await uow.animal_weights.update(w)


async def void(
    uow: UnitOfWork,
    tenant_id: UUID,
    actor_user_id: UUID,
    payload: VoidEventInput,
    *,
    from_trade: bool = False,
) -> VoidEventOutput:
    """Void the event and undo its effects without committing.

    An event created by a purchase or sale of animals is voided with its
    trade (`from_trade`), never on its own: the trade's money would stay.
    """
    reason = (payload.reason or "").strip()
    if not reason:
        raise ValidationError("Indica el motivo de la anulación")

    # Locked until commit: two concurrent voids of the same event would both
    # see it not voided and revert it twice (e.g. return the straws twice).
    # The second one waits here and then finds it voided.
    event = await uow.animal_events.get(tenant_id, payload.event_id, for_update=True)
    if event is None or event.animal_id != payload.animal_id:
        raise NotFound("Event not found")
    if event.is_voided:
        raise ValidationError("El evento ya está anulado")
    if not from_trade and (event.data or {}).get("trade_id"):
        raise ValidationError(
            "Este evento es parte de una compra o venta: anúlela desde Finanzas → Compras y ventas",
            details={"trade_id": str(event.data["trade_id"])},
        )
    # A sale dated before the animal's other events (recorded late, or its
    # date corrected) must still be undoable with its trade: voiding it only
    # puts back the status the animal had when the sale was registered.
    trade_sale = from_trade and event.type in DISPOSITION_EVENTS
    last = await uow.animal_events.last_active(tenant_id, payload.animal_id)
    if not trade_sale and (last is None or last.id != event.id):
        raise ValidationError(
            "Solo se puede anular el último evento del animal",
            details={"last_event_id": str(last.id) if last else None},
        )
    animal = await uow.animals.get(tenant_id, payload.animal_id)
    if animal is None:
        raise NotFound("Animal not found")

    out = VoidEventOutput(event=event)
    if event.type == AnimalEventType.CALVING.value:
        await _void_calving(uow, tenant_id, animal, event, out)
    elif event.type == AnimalEventType.BIRTH.value:
        await _remove_calf(uow, tenant_id, animal, event, out)
    elif event.type == AnimalEventType.DRY_OFF.value:
        await _void_dry_off(uow, tenant_id, animal, event, out)
    elif event.type in DISPOSITION_EVENTS:
        await _void_disposition(uow, tenant_id, animal, event, out)
    elif event.type == AnimalEventType.ABORTION.value:
        await _void_abortion(uow, tenant_id, animal, event, out)
    elif event.type in SERVICE_EVENTS:
        await _void_service(uow, tenant_id, event, out)
    elif event.type == AnimalEventType.WEANING.value:
        await _remove_weighing(uow, tenant_id, event)
    if event.type in (AnimalEventType.WEANING.value, AnimalEventType.CASTRATION.value) and (
        event.effects or {}
    ).get("status_advanced"):
        # Back to the status it had before the event moved it
        out.new_status_id = await _restore_status(uow, tenant_id, animal, event.effects, None)

    event.void(reason, actor_user_id)
    out.event = await uow.animal_events.update(event)
    return out
