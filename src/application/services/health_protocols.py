"""What each health protocol has due, computed live from the health records.

For every active protocol and every animal it applies to on day D:

- applies to: an active animal (not deleted, not sold/dead/culled) that
  matches the scope (ALL; FEMALES; LOT = its current lot) and, when the
  protocol sets them, the age range in whole months (animals without a birth
  date are left out of protocols with an age range);
- last application: the latest (not deleted) health record of the animal
  that points at the protocol, or, for records registered without one, has
  the protocol's event type and its product as vaccine or medication name
  (case and surrounding spaces ignored);
- next due date: last application day (Ecuador) + interval_days; an animal
  never given it is due on D itself (`first_time: true`);
- it is listed when next due <= D + within_days. `status` is OVERDUE (due
  before D), DUE (due on D) or UPCOMING.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID

from src.domain.models.animal import Animal
from src.domain.models.health_protocol import HealthProtocol, ProtocolScope
from src.utils.datetime_tz import local_date


@dataclass(slots=True)
class ProtocolDue:
    protocol: HealthProtocol
    animal: Animal
    due_date: date
    last_applied_on: date | None
    status: str  # OVERDUE | DUE | UPCOMING

    @property
    def first_time(self) -> bool:
        return self.last_applied_on is None

    def days_until(self, on_date: date) -> int:
        return (self.due_date - on_date).days


def age_in_months(birth_date: date, on_date: date) -> int:
    months = (on_date.year - birth_date.year) * 12 + (on_date.month - birth_date.month)
    if on_date.day < birth_date.day:
        months -= 1
    return months


def protocol_applies(protocol: HealthProtocol, animal: Animal, on_date: date) -> bool:
    if protocol.scope == ProtocolScope.FEMALES and (animal.sex or "").upper() != "FEMALE":
        return False
    if protocol.scope == ProtocolScope.LOT and (
        protocol.lot_id is None or animal.current_lot_id != protocol.lot_id
    ):
        return False
    if protocol.min_age_months is not None or protocol.max_age_months is not None:
        if animal.birth_date is None:
            return False
        months = age_in_months(animal.birth_date, on_date)
        if protocol.min_age_months is not None and months < protocol.min_age_months:
            return False
        if protocol.max_age_months is not None and months > protocol.max_age_months:
            return False
    return True


def _norm(text: str | None) -> str:
    return (text or "").strip().lower()


def last_application_by_protocol(
    protocols: Iterable[HealthProtocol],
    rows: Iterable[tuple],
) -> dict[tuple[UUID, UUID], date]:
    """{(protocol_id, animal_id): last application day} from the grouped rows.

    `rows`: (animal_id, protocol_id, event_type, vaccine_name, medication,
    occurred_at), see HealthProtocolsSQLAlchemyRepository.last_applications.
    """
    protocols = list(protocols)
    by_id = {p.id: p for p in protocols}
    by_product: dict[tuple[str, str], list[HealthProtocol]] = {}
    for p in protocols:
        if p.product:
            by_product.setdefault((p.event_type, _norm(p.product)), []).append(p)

    last: dict[tuple[UUID, UUID], date] = {}

    def keep(protocol_id: UUID, animal_id: UUID, when: datetime) -> None:
        day = local_date(when)
        key = (protocol_id, animal_id)
        if key not in last or day > last[key]:
            last[key] = day

    for animal_id, protocol_id, event_type, vaccine, medication, when in rows:
        if protocol_id is not None:
            if protocol_id in by_id:
                keep(protocol_id, animal_id, when)
            continue
        matched: set[UUID] = set()
        for name in (vaccine, medication):
            for p in by_product.get((event_type, _norm(name)), []):
                matched.add(p.id)
        for pid in matched:
            keep(pid, animal_id, when)
    return last


def compute_due(
    protocols: Iterable[HealthProtocol],
    animals: Iterable[Animal],
    last_applied: dict[tuple[UUID, UUID], date],
    on_date: date,
    within_days: int = 0,
) -> list[ProtocolDue]:
    horizon = on_date + timedelta(days=within_days)
    animals = list(animals)
    out: list[ProtocolDue] = []
    for p in protocols:
        if not p.active or p.deleted_at is not None:
            continue
        for a in animals:
            if not protocol_applies(p, a, on_date):
                continue
            last = last_applied.get((p.id, a.id))
            due = last + timedelta(days=p.interval_days) if last else on_date
            if due > horizon:
                continue
            status = "OVERDUE" if due < on_date else ("DUE" if due == on_date else "UPCOMING")
            out.append(ProtocolDue(p, a, due, last, status))
    out.sort(key=lambda d: (d.due_date, d.protocol.name, d.animal.tag))
    return out


async def load_protocols_due(
    uow,
    tenant_id: UUID,
    on_date: date,
    *,
    within_days: int = 0,
    animals: list[Animal] | None = None,
    protocol_id: UUID | None = None,
) -> list[ProtocolDue]:
    """Due applications of the tenant's active protocols, in three queries.

    `animals` are the active animals of the herd (loaded when not given).
    """
    protocols = await uow.health_protocols.list(tenant_id, active=True)
    if protocol_id is not None:
        protocols = [p for p in protocols if p.id == protocol_id]
    if not protocols:
        return []
    if animals is None:
        animals = await uow.animals.list(tenant_id, is_active=True)
    animals = [a for a in animals if a.disposition_at is None]
    rows = await uow.health_protocols.last_applications(tenant_id, protocols)
    last = last_application_by_protocol(protocols, rows)
    return compute_due(protocols, animals, last, on_date, within_days)
