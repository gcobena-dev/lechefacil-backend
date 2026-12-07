from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4


def parse_scale_date(fecha: str | None) -> date | None:
    """The scale's DD/MM/YYYY date as a `date` (None when it is not one)."""
    if not fecha:
        return None
    try:
        return datetime.strptime(fecha.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


#: Scale clocks reset to garbage (01/01/2000, 00/01/2008...). A weighing day is
#: believable from this year on, at most this many days before the server got
#: it and at most this many days after (time zones, a clock a bit ahead).
MIN_SCALE_YEAR = 2024
MAX_SCALE_DAYS_BEFORE = 60
MAX_SCALE_DAYS_AFTER = 1
INVALID_CLOCK_REASON = "Fecha del reloj de la balanza inválida"


def plausible_scale_day(day: date, received: date | None) -> bool:
    """False for a scale date that can't be the real weighing day.

    `received` is the (local) day the server got the record; without it only
    the year is checked.
    """
    if day.year < MIN_SCALE_YEAR:
        return False
    if received is None:
        return True
    return (
        received - timedelta(days=MAX_SCALE_DAYS_BEFORE)
        <= day
        <= received + timedelta(days=MAX_SCALE_DAYS_AFTER)
    )


def scale_shift(turno: str | None, hora: str | None) -> str:
    """AM/PM of a weighing: the scale's own `turno`, else from `hora` (HH:MM:SS)."""
    value = (turno or "").strip().upper()
    if value in {"AM", "PM"}:
        return value
    try:
        return "PM" if int((hora or "0").split(":")[0]) >= 12 else "AM"
    except ValueError:
        return "AM"


@dataclass(slots=True)
class ScaleDeviceRecord:
    id: UUID
    tenant_id: UUID
    device_id: UUID
    device_record_id: int
    codigo: str
    peso: Decimal
    fecha: str
    hora: str
    turno: str
    status: str  # pending | imported | rejected
    matched_animal_id: UUID | None = None
    milk_production_id: UUID | None = None
    batch_id: UUID | None = None
    record_date: date | None = None
    status_reason: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def shift(self) -> str:
        return scale_shift(self.turno, self.hora)

    @property
    def day(self) -> date | None:
        return self.record_date or parse_scale_date(self.fecha)

    @classmethod
    def create(
        cls,
        *,
        tenant_id: UUID,
        device_id: UUID,
        device_record_id: int,
        codigo: str,
        peso: Decimal,
        fecha: str,
        hora: str,
        turno: str,
        batch_id: UUID,
    ) -> ScaleDeviceRecord:
        now = datetime.now(UTC)
        return cls(
            id=uuid4(),
            tenant_id=tenant_id,
            device_id=device_id,
            device_record_id=device_record_id,
            codigo=codigo,
            peso=peso,
            fecha=fecha,
            hora=hora,
            turno=turno,
            status="pending",
            batch_id=batch_id,
            record_date=parse_scale_date(fecha),
            created_at=now,
            updated_at=now,
        )


def weighing_changed(before: ScaleDeviceRecord, after: ScaleDeviceRecord) -> bool:
    """The scale resent the record with another weight or shift."""
    return Decimal(before.peso) != Decimal(after.peso) or before.shift != after.shift
