"""Shared rules for registering milk productions (form, bulk and scale import)."""

from __future__ import annotations

from datetime import UTC, datetime, time
from datetime import date as DtDate
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from src.application.errors import NotFound, ValidationError
from src.application.interfaces.unit_of_work import UnitOfWork
from src.domain.models.animal import Animal
from src.domain.models.animal_status import INACTIVE_STATUS_CODES

#: A production's timestamp is its business day plus a fixed hour per shift.
SHIFT_HOURS = {"AM": 6, "PM": 18}
#: When each milking starts on the farm (Ecuador local time). The PM one is the
#: hour from which Hoy counts it as pending.
SHIFT_STARTS_LOCAL = {"AM": time(6, 0), "PM": time(14, 0)}


def to_liters(input_unit: str, quantity: Decimal, density: Decimal) -> tuple[Decimal, list[str]]:
    warnings: list[str] = []
    if density < Decimal("1.02") or density > Decimal("1.04"):
        warnings.append("density out of typical range (1.02–1.04)")
    if input_unit == "l":
        vol = quantity
    elif input_unit == "kg":
        vol = quantity / density
    elif input_unit == "lb":
        vol = (quantity / Decimal("2.20462")) / density
    else:
        raise ValueError("invalid unit")
    return (vol.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP), warnings)


def shift_datetime(day: DtDate, shift: str) -> datetime:
    """Timestamp stored for a production of `day` in `shift` (AM 06:00, PM 18:00 UTC)."""
    return datetime.combine(day, time(hour=SHIFT_HOURS.get(shift.upper(), 6))).replace(tzinfo=UTC)


def shift_start_local(day: DtDate, shift: str) -> datetime:
    """Start of a milking shift on `day`, as an aware Ecuador-local datetime."""
    from src.utils.datetime_tz import DEFAULT_TZ

    start = SHIFT_STARTS_LOCAL.get(shift.upper(), SHIFT_STARTS_LOCAL["AM"])
    return datetime.combine(day, start, tzinfo=DEFAULT_TZ)


def shift_of(dt: datetime) -> str:
    return "AM" if dt.hour < 12 else "PM"


async def ensure_milkable_animal(uow: UnitOfWork, tenant_id: UUID, animal_id: UUID) -> Animal:
    """The animal a production is registered for: of this farm, female and active.

    Raises 404 when the animal is not of the tenant and 422 when it is a male or
    has been sold, died or culled.
    """
    animal = await uow.animals.get(tenant_id, animal_id)
    if animal is None:
        raise NotFound("Animal not found")
    if (animal.sex or "").upper() == "MALE":
        raise ValidationError(
            "No se puede registrar leche de un macho",
            details={"animal_id": str(animal_id), "reason": "male"},
        )
    inactive = animal.disposition_at is not None
    if not inactive and animal.status_id:
        status = await uow.animal_statuses.get_by_id(animal.status_id)
        inactive = bool(status and status.code in INACTIVE_STATUS_CODES)
    if inactive:
        raise ValidationError(
            "No se puede registrar leche de un animal dado de baja",
            details={"animal_id": str(animal_id), "reason": "inactive"},
        )
    return animal
