"""Services waiting for a pregnancy check, overdue ones included.

A service needs a check once it is `min_days` (35) old and still PENDING,
as long as it is still the cow's current service: not followed by a newer
service (that one is what matters now) and not closed by a later calving.
The cow must still be in the herd. Each item carries `days_since_service`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from src.application.interfaces.unit_of_work import UnitOfWork
from src.domain.models.animal_status import INACTIVE_STATUS_CODES
from src.domain.models.insemination import Insemination
from src.utils.datetime_tz import local_date, local_today


@dataclass(slots=True)
class PendingCheck:
    insemination: Insemination
    days_since_service: int


def select_pending_checks(
    candidates: list[Insemination],
    *,
    on_date: date,
    latest_service_id: dict[UUID, UUID],
    last_calving: dict[UUID, date],
    active_animal_ids: set[UUID],
) -> list[PendingCheck]:
    """Keep the candidates that are still each cow's open cycle."""
    out: list[PendingCheck] = []
    for ins in candidates:
        if ins.animal_id not in active_animal_ids:
            continue
        if latest_service_id.get(ins.animal_id) != ins.id:
            continue
        service_day = local_date(ins.service_date)
        calving = last_calving.get(ins.animal_id)
        if calving is not None and calving > service_day:
            continue
        out.append(PendingCheck(ins, (on_date - service_day).days))
    out.sort(key=lambda p: -p.days_since_service)
    return out


async def execute(
    uow: UnitOfWork,
    tenant_id: UUID,
    min_days: int = 35,
    max_days: int | None = None,
    on_date: date | None = None,
) -> list[PendingCheck]:
    today = on_date or local_today()
    candidates = await uow.inseminations.get_pending_checks(
        tenant_id, min_days=min_days, max_days=max_days, on_date=today
    )
    if not candidates:
        return []
    animal_ids = list({c.animal_id for c in candidates})
    animals = await uow.animals.get_many(tenant_id, animal_ids)
    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    inactive = {s.id for s in statuses if s.code in INACTIVE_STATUS_CODES}
    active = {
        a.id for a in animals.values() if a.disposition_at is None and a.status_id not in inactive
    }
    services = await uow.inseminations.list_services_up_to(tenant_id, today, animal_ids=animal_ids)
    latest: dict[UUID, tuple] = {}
    for s in services:
        key = (s.service_date, s.created_at, str(s.id))
        if s.animal_id not in latest or key > latest[s.animal_id][0]:
            latest[s.animal_id] = (key, s.id)
    lactations = await uow.lactations.list_started_by(tenant_id, today, animal_ids=animal_ids)
    last_calving: dict[UUID, date] = {}
    for lac in lactations:
        if lac.animal_id not in last_calving or lac.start_date > last_calving[lac.animal_id]:
            last_calving[lac.animal_id] = lac.start_date
    return select_pending_checks(
        candidates,
        on_date=today,
        latest_service_id={a: v[1] for a, v in latest.items()},
        last_calving=last_calving,
        active_animal_ids=active,
    )
