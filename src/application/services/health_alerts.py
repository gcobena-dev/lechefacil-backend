"""Health alerts of the herd, computed live from the health records.

Used by the dashboard (`/dashboard/alerts`, `/dashboard/vet-alerts`):

- milk withdrawal: the animal's milk must not be sold until `until`;
- treatment: a treatment whose duration covers the day;
- vaccination: a next dose due within `days_ahead` days or overdue (up to
  `OVERDUE_DOSE_DAYS` days late), unless the animal has already been given that
  vaccine again since it was scheduled.

Animals that were deleted or left the herd (sold, dead, culled) are left out.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from src.domain.models.animal import Animal
from src.domain.models.health_record import HealthRecord
from src.utils.datetime_tz import local_date

KIND_ORDER = {"milk_withdrawal": 0, "treatment": 1, "vaccination": 2}
#: Overdue doses older than this are taken as forgotten reminders and dropped.
OVERDUE_DOSE_DAYS = 60


@dataclass(slots=True)
class HealthAlert:
    kind: str  # milk_withdrawal | treatment | vaccination
    priority: str  # high | medium | low
    animal: Animal
    record: HealthRecord
    #: Withdrawal end, treatment end or vaccination due date.
    until: date

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.animal.id}:{self.record.id}"

    @property
    def animal_label(self) -> str:
        return f"{self.animal.tag} {self.animal.name}" if self.animal.name else self.animal.tag

    @property
    def message(self) -> str:
        day = self.until.strftime("%d/%m")
        if self.kind == "milk_withdrawal":
            return f"{self.animal_label} - Retiro de leche hasta {day}"
        if self.kind == "treatment":
            return f"{self.animal_label} - En tratamiento hasta {day}"
        if self.overdue:
            return f"{self.animal_label} - Vacuna atrasada desde el {day}"
        return f"{self.animal_label} - Vacuna pendiente el {day}"

    @property
    def overdue(self) -> bool:
        return self.kind == "vaccination" and self.priority == "high"

    @property
    def title(self) -> str:
        return {
            "milk_withdrawal": "Retiro de leche",
            "treatment": "En tratamiento",
            "vaccination": "Vacunación pendiente",
        }[self.kind]

    @property
    def details(self) -> str:
        r = self.record
        what = r.medication or r.vaccine_name or r.notes or r.event_type
        day = self.until.strftime("%d/%m/%Y")
        if self.kind == "vaccination":
            label = "dosis atrasada desde" if self.overdue else "próxima dosis"
            return f"{r.vaccine_name or 'Vacuna'} - {label} {day}"
        return f"Hasta {day} - {what}"


def _treatment_end(record: HealthRecord) -> date:
    return local_date(record.occurred_at) + timedelta(days=max((record.duration_days or 1) - 1, 0))


async def collect_health_alerts(
    uow, tenant_id: UUID, on_date: date, *, days_ahead: int = 7
) -> list[HealthAlert]:
    repo = uow.health_records
    withdrawals = await repo.get_active_withdrawals(tenant_id, on_date)
    treatments = await repo.get_ongoing_treatments(tenant_id, on_date)
    vaccinations = await repo.get_upcoming_vaccinations(
        tenant_id, days_ahead=days_ahead, on_date=on_date, days_back=OVERDUE_DOSE_DAYS
    )

    animal_ids = {r.animal_id for r in [*withdrawals, *treatments, *vaccinations]}
    animals = {
        aid: a
        for aid, a in (await uow.animals.get_many(tenant_id, animal_ids)).items()
        if a.disposition_at is None
    }

    # One alert per animal and kind: the record that lasts longest / is due first.
    best: dict[tuple[str, UUID], HealthAlert] = {}

    def keep(kind: str, priority: str, r: HealthRecord, until: date, later_wins: bool) -> None:
        key = (kind, r.animal_id)
        current = best.get(key)
        if current is None or (until > current.until if later_wins else until < current.until):
            best[key] = HealthAlert(kind, priority, animals[r.animal_id], r, until)

    for r in withdrawals:
        if r.animal_id in animals and r.withdrawal_until:
            keep("milk_withdrawal", "high", r, r.withdrawal_until, True)
    for r in treatments:
        if r.animal_id in animals:
            keep("treatment", "medium", r, _treatment_end(r), True)

    if vaccinations:
        # A dose already given after the reminder was set clears it.
        given = await repo.list_for_tenant(
            tenant_id,
            event_type="VACCINATION",
            date_from=min(local_date(v.occurred_at) for v in vaccinations),
            limit=10_000,
        )
        given_records = given[0]
        for r in vaccinations:
            if r.animal_id not in animals:
                continue
            superseded = any(
                g.animal_id == r.animal_id
                and g.id != r.id
                and g.occurred_at > r.occurred_at
                and (g.vaccine_name or "").strip().lower() == (r.vaccine_name or "").strip().lower()
                for g in given_records
            )
            if superseded:
                continue
            if r.next_dose_date < on_date:
                priority = "high"  # overdue
            elif r.next_dose_date <= on_date + timedelta(days=1):
                priority = "medium"
            else:
                priority = "low"
            keep("vaccination", priority, r, r.next_dose_date, False)

    return sorted(best.values(), key=lambda a: (KIND_ORDER[a.kind], a.until, a.animal.tag))
