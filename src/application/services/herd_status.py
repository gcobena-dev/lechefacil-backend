"""Reproductive status of every cow, computed live from its records.

Nothing here is stored: the status is derived on every read from the animal
(sex, status, labels, disposition), its lactations and its services
(inseminations), as of a given day. The batch loader resolves a whole herd
with a handful of queries (no query per animal).

Rules of `repro_status` (first match wins), on day D:

1. DESCARTE: the animal left the herd (status SOLD / DEAD / CULLED or a
   disposition date) or is marked for cull (a label "descarte", any case).
2. Males have no reproductive status (None). Sex not recorded counts as female
   when the status is one only a female can have (LACTATING, HEIFER, ...).
3. The *current service* is the latest insemination with service date <= D,
   unless the cow calved after it (that calving closed its cycle).
   The cow is *pregnant* when that service is CONFIRMED, or when her status is
   PREGNANT_DRY / PREGNANT_HEIFER (bred by natural service, never recorded).
4. Never calved (no lactation on or before D and a status other than
   LACTATING / DRY / PREGNANT_DRY): PRENADA if pregnant, SERVIDA if the current
   service is PENDING, else NOVILLA.
5. Calved and dry (her last lactation ended on or before D, or no open
   lactation and status DRY / PREGNANT_DRY): SECA, even when pregnant (the
   expected calving and the dry-off date are still reported).
6. Calved and in milk: PRENADA if pregnant; SERVIDA if the current service is
   PENDING; FRESCA if days in milk <= 21 (and not served); else VACIA.

Derived dates:

- `days_in_milk` = D - start of the open lactation (None when dry or unknown).
- `expected_calving_date` = the service's expected calving date (or service +
  283 days) for a pregnant cow whose pregnancy comes from a recorded service.
- `dry_off_date` = expected calving - 60 days (pregnant cows that have calved;
  a heifer has never been milked).
- `next_heat_date` = service + 21 days while the service is PENDING.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID

from src.domain.models.animal import Animal
from src.domain.models.animal_status import INACTIVE_STATUS_CODES
from src.domain.models.insemination import GESTATION_DAYS
from src.domain.models.lactation import Lactation
from src.utils.datetime_tz import local_date


class ReproStatus:
    NOVILLA = "NOVILLA"
    VACIA = "VACIA"
    SERVIDA = "SERVIDA"
    PRENADA = "PRENADA"
    SECA = "SECA"
    FRESCA = "FRESCA"
    DESCARTE = "DESCARTE"


REPRO_STATUSES = (
    ReproStatus.NOVILLA,
    ReproStatus.VACIA,
    ReproStatus.SERVIDA,
    ReproStatus.PRENADA,
    ReproStatus.SECA,
    ReproStatus.FRESCA,
    ReproStatus.DESCARTE,
)

PREGNANT_STATUS_CODES = frozenset({"PREGNANT_DRY", "PREGNANT_HEIFER"})
CALVED_STATUS_CODES = frozenset({"LACTATING", "DRY", "PREGNANT_DRY"})
DRY_STATUS_CODES = frozenset({"DRY", "PREGNANT_DRY"})
FEMALE_STATUS_CODES = frozenset({"LACTATING", "DRY", "PREGNANT_DRY", "HEIFER", "PREGNANT_HEIFER"})
CULL_LABELS = frozenset({"descarte", "para descarte"})

FRESH_DAYS = 21
DRY_OFF_DAYS_BEFORE_CALVING = 60
HEAT_CYCLE_DAYS = 21


@dataclass(slots=True)
class ServiceInfo:
    """The bits of an insemination the status derivation needs."""

    id: UUID
    service_date: date
    pregnancy_status: str  # PENDING | CONFIRMED | OPEN | LOST
    expected_calving_date: date | None = None


@dataclass(slots=True)
class AnimalHerdStatus:
    animal_id: UUID
    repro_status: str | None
    days_in_milk: int | None = None
    lactation_number: int | None = None
    lactation_id: UUID | None = None  # the open lactation
    last_calving_date: date | None = None
    last_service_id: UUID | None = None
    last_service_date: date | None = None
    last_service_status: str | None = None
    days_since_service: int | None = None
    pregnant: bool = False
    #: Calved and not dried off on the day (days_in_milk may still be unknown).
    in_milk: bool = False
    expected_calving_date: date | None = None
    dry_off_date: date | None = None
    next_heat_date: date | None = None


def is_marked_for_cull(labels: Iterable[str] | None) -> bool:
    return any((label or "").strip().lower() in CULL_LABELS for label in labels or [])


def derive_herd_status(
    *,
    animal_id: UUID,
    on_date: date,
    sex: str | None,
    status_code: str | None,
    labels: Iterable[str] | None = None,
    disposition_at: datetime | None = None,
    lactations: Iterable[Lactation] = (),
    service: ServiceInfo | None = None,
) -> AnimalHerdStatus:
    """Status of one animal on `on_date` (see the module docstring for the rules).

    `lactations` are the animal's lactations (any order; those starting after
    `on_date` are ignored) and `service` its latest service on or before it.
    """
    past = [lac for lac in lactations if lac.start_date <= on_date]
    last_lac = max(past, key=lambda lac: (lac.start_date, lac.number), default=None)
    last_calving = last_lac.start_date if last_lac else None
    lac_open = last_lac is not None and (last_lac.end_date is None or last_lac.end_date > on_date)

    result = AnimalHerdStatus(
        animal_id=animal_id,
        repro_status=None,
        lactation_number=last_lac.number if last_lac else None,
        last_calving_date=last_calving,
    )
    if lac_open:
        result.lactation_id = last_lac.id
        result.days_in_milk = (on_date - last_lac.start_date).days

    if (
        (status_code in INACTIVE_STATUS_CODES)
        or disposition_at is not None
        or is_marked_for_cull(labels)
    ):
        result.repro_status = ReproStatus.DESCARTE
        return result
    # Sex not recorded: a status only a female can have says it.
    if (sex or "").upper() != "FEMALE" and not (sex is None and status_code in FEMALE_STATUS_CODES):
        return result

    # A calving after the service closes that cycle: she is open again.
    if service is not None and last_calving is not None and last_calving > service.service_date:
        service = None
    if service is not None and service.service_date > on_date:
        service = None

    pending = service is not None and service.pregnancy_status == "PENDING"
    confirmed = service is not None and service.pregnancy_status == "CONFIRMED"
    pregnant = confirmed or status_code in PREGNANT_STATUS_CODES
    result.pregnant = pregnant

    if service is not None:
        result.last_service_id = service.id
        result.last_service_date = service.service_date
        result.last_service_status = service.pregnancy_status
        result.days_since_service = (on_date - service.service_date).days
        if pending:
            result.next_heat_date = service.service_date + timedelta(days=HEAT_CYCLE_DAYS)
        if confirmed:
            result.expected_calving_date = service.expected_calving_date or (
                service.service_date + timedelta(days=GESTATION_DAYS)
            )
            result.dry_off_date = result.expected_calving_date - timedelta(
                days=DRY_OFF_DAYS_BEFORE_CALVING
            )

    calved = last_lac is not None or status_code in CALVED_STATUS_CODES
    if not calved:
        # A heifer has never been milked: there is nothing to dry off.
        result.dry_off_date = None
        if pregnant:
            result.repro_status = ReproStatus.PRENADA
        elif pending:
            result.repro_status = ReproStatus.SERVIDA
        else:
            result.repro_status = ReproStatus.NOVILLA
        return result

    in_milk = lac_open or (last_lac is None and status_code not in DRY_STATUS_CODES)
    result.in_milk = in_milk
    if not in_milk:
        result.repro_status = ReproStatus.SECA
        return result

    if pregnant:
        result.repro_status = ReproStatus.PRENADA
    elif pending:
        result.repro_status = ReproStatus.SERVIDA
    elif result.days_in_milk is not None and result.days_in_milk <= FRESH_DAYS:
        result.repro_status = ReproStatus.FRESCA
    else:
        result.repro_status = ReproStatus.VACIA
    return result


def _latest_service_by_animal(inseminations) -> dict[UUID, ServiceInfo]:
    """Latest service per animal (by service date, then creation)."""
    best: dict[UUID, tuple] = {}
    for ins in inseminations:
        key = (ins.service_date, ins.created_at, str(ins.id))
        current = best.get(ins.animal_id)
        if current is None or key > current[0]:
            best[ins.animal_id] = (key, ins)
    out: dict[UUID, ServiceInfo] = {}
    for animal_id, (_, ins) in best.items():
        ecd = ins.expected_calving_date
        out[animal_id] = ServiceInfo(
            id=ins.id,
            service_date=local_date(ins.service_date),
            pregnancy_status=ins.pregnancy_status,
            expected_calving_date=local_date(ecd) if isinstance(ecd, datetime) else ecd,
        )
    return out


async def load_herd_status(
    uow,
    tenant_id: UUID,
    animals: Iterable[Animal],
    on_date: date,
    *,
    status_code_by_id: dict[UUID, str] | None = None,
) -> dict[UUID, AnimalHerdStatus]:
    """Status of each of `animals` on `on_date`, in three queries."""
    animals = list(animals)
    if not animals:
        return {}
    ids = [a.id for a in animals]
    if status_code_by_id is None:
        statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
        status_code_by_id = {s.id: s.code for s in statuses}
    lactations = await uow.lactations.list_started_by(tenant_id, on_date, animal_ids=ids)
    services = await uow.inseminations.list_services_up_to(tenant_id, on_date, animal_ids=ids)

    lacs_by_animal: dict[UUID, list[Lactation]] = {}
    for lac in lactations:
        lacs_by_animal.setdefault(lac.animal_id, []).append(lac)
    latest_service = _latest_service_by_animal(services)

    return {
        a.id: derive_herd_status(
            animal_id=a.id,
            on_date=on_date,
            sex=a.sex,
            status_code=status_code_by_id.get(a.status_id) if a.status_id else None,
            labels=a.labels,
            disposition_at=a.disposition_at,
            lactations=lacs_by_animal.get(a.id, []),
            service=latest_service.get(a.id),
        )
        for a in animals
    }
