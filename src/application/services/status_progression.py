"""The status follows the animal as it grows.

Only the growing stages move, and only forward; a status set by hand to
anything else (lactating, dry, sold...) is never touched:

- CALF, once weaned (a WEANING event) or 8 months old:
  - female: HEIFER (PREGNANT_HEIFER if she already carries a confirmed service);
  - male: STEER if castrated, BULL from 24 months, else YOUNG_BULL.
- YOUNG_BULL: STEER once castrated, BULL from 24 months.
- BULL: STEER once castrated.

The same ages as the live category (services/growth), so the status and the
category agree. It runs when a WEANING or CASTRATION event is registered and
every morning for the whole herd (infrastructure/scheduler).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from src.application.services.growth import BULL_MONTHS, CALF_MONTHS, castrated_ids
from src.application.services.health_protocols import age_in_months

GROWING_STATUS_CODES = ("CALF", "YOUNG_BULL", "BULL")


def next_status(
    code: str | None,
    sex: str | None,
    birth_date: date | None,
    on_date: date,
    *,
    castrated: bool = False,
    weaned: bool = False,
    pregnant: bool = False,
) -> str | None:
    """The status the animal should move to, or None to keep it."""
    sex = (sex or "").upper()
    months = age_in_months(birth_date, on_date) if birth_date else None
    adult = months is not None and months >= BULL_MONTHS
    if code == "CALF":
        if not (weaned or (months is not None and months >= CALF_MONTHS)):
            return None
        if sex == "FEMALE":
            return "PREGNANT_HEIFER" if pregnant else "HEIFER"
        if sex == "MALE":
            if castrated:
                return "STEER"
            return "BULL" if adult else "YOUNG_BULL"
        return None
    if sex != "MALE":
        return None
    if code == "YOUNG_BULL":
        if castrated:
            return "STEER"
        return "BULL" if adult else None
    if code == "BULL" and castrated:
        return "STEER"
    return None


async def _status_ids(uow, tenant_id: UUID) -> dict[str, UUID]:
    """Code -> id, the farm's own status before the system default."""
    out: dict[str, UUID] = {}
    for s in await uow.animal_statuses.list_for_tenant(tenant_id):
        if s.tenant_id is not None or s.code not in out:
            out[s.code] = s.id
    return out


async def advance_animal(uow, tenant_id: UUID, animal, on_date: date) -> UUID | None:
    """Move one animal to its next status. Returns the new status id, or None."""
    from src.application.use_cases.animals.register_event import has_confirmed_pregnancy

    ids = await _status_ids(uow, tenant_id)
    code = next((c for c, i in ids.items() if i == animal.status_id), None)
    if code not in GROWING_STATUS_CODES:
        return None
    castrated = animal.id in await castrated_ids(uow, tenant_id)
    weaned = any(
        e.animal_id == animal.id and e.voided_at is None
        for e in await uow.animal_events.list_by_type(tenant_id, "WEANING")
    )
    pregnant = (
        code == "CALF"
        and (animal.sex or "").upper() == "FEMALE"
        and await has_confirmed_pregnancy(uow, tenant_id, animal)
    )
    target = next_status(
        code,
        animal.sex,
        animal.birth_date,
        on_date,
        castrated=castrated,
        weaned=weaned,
        pregnant=pregnant,
    )
    new_id = ids.get(target) if target else None
    if new_id is None or new_id == animal.status_id:
        return None
    updated = await uow.animals.update(
        tenant_id=tenant_id,
        animal_id=animal.id,
        data={"status_id": new_id, "updated_at": datetime.now(UTC)},
        expected_version=animal.version,
    )
    return new_id if updated is not None else None


async def advance_herd(uow, tenant_id: UUID, on_date: date) -> int:
    """Move every growing animal of the farm that is due. Returns how many moved."""
    from src.application.use_cases.animals.register_event import has_confirmed_pregnancy

    ids = await _status_ids(uow, tenant_id)
    code_of = {i: c for c, i in ids.items()}
    growing = [ids[c] for c in GROWING_STATUS_CODES if c in ids]
    if not growing:
        return 0
    animals = await uow.animals.list(tenant_id, status_ids=growing)
    animals = [a for a in animals if a.disposition_at is None]
    if not animals:
        return 0
    castrated = await castrated_ids(uow, tenant_id)
    weaned = {
        e.animal_id
        for e in await uow.animal_events.list_by_type(tenant_id, "WEANING")
        if e.voided_at is None
    }
    moved = 0
    for a in animals:
        code = code_of.get(a.status_id)
        # Pregnancy only matters for a female calf that is due (few, one query each)
        due = next_status(
            code, a.sex, a.birth_date, on_date, castrated=a.id in castrated, weaned=a.id in weaned
        )
        if due is None:
            continue
        if due == "HEIFER" and await has_confirmed_pregnancy(uow, tenant_id, a):
            due = "PREGNANT_HEIFER"
        new_id = ids.get(due)
        if new_id is None:
            continue
        updated = await uow.animals.update(
            tenant_id=tenant_id,
            animal_id=a.id,
            data={"status_id": new_id, "updated_at": datetime.now(UTC)},
            expected_version=a.version,
        )
        if updated is not None:
            moved += 1
    return moved
