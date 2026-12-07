"""Extended reproduction KPIs for a date range, computed live.

Sources: lactations (one per calving), inseminations (services) and the
animals. Voided events leave no trace here: voiding a calving removes its
lactation and voiding a service deletes the insemination, and deleted rows
are never loaded.

Formulas (range = [date_from, date_to], Ecuador days):

- Calving interval: days between two consecutive calvings of the same cow,
  for each calving inside the range that has a previous one. Average + count.
- Days open: days from a calving to the conception that followed it, for
  conceptions inside the range. The conception is the first CONFIRMED service
  after the calving (and before the next calving); when the cow calved again
  without a confirmed service on record, next calving - 283 days.
- Services per conception: resolved services (CONFIRMED, OPEN or LOST, with
  service date in the range) / CONFIRMED ones. PENDING services are left out
  (their outcome is unknown).
- Conception rate: CONFIRMED / resolved services, overall, by sire (catalog
  bull, "Sin toro" when none) and by technician (trimmed, case-insensitive;
  "Sin registrar" when empty).
- 21-day heat detection rate (HDR) and pregnancy rate (PR), approximation of
  the standard DairyComp method: the range is split in consecutive 21-day
  cycles starting at date_from (only complete cycles). On each cycle's first
  day a cow is *eligible* when she is in the herd, in milk, past the voluntary
  waiting period (`vwp_days`, default 50 days in milk) and not pregnant (her
  current service is not CONFIRMED). That state is rebuilt from dated records
  only (lactations, services and their results), never from today's status.
  HDR = eligible cows served in the cycle / eligible cows; PR = eligible cows
  whose service in the cycle ended CONFIRMED / eligible cows. Both are summed
  over cycles (sum served / sum eligible).
  PR only counts cycles that ended at least 35 days before today, so that
  their services had time to be checked.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from uuid import UUID

from src.application.services.herd_status import ServiceInfo, derive_herd_status
from src.domain.models.insemination import GESTATION_DAYS
from src.utils.datetime_tz import local_date

CYCLE_DAYS = 21
DEFAULT_VWP_DAYS = 50
PREGNANCY_CHECK_DAYS = 35
RESOLVED = frozenset({"CONFIRMED", "OPEN", "LOST"})
NO_SIRE = "Sin toro"
NO_TECHNICIAN = "Sin registrar"


@dataclass(slots=True)
class Service:
    """The bits of an insemination the KPIs need (service_date as a local day)."""

    id: UUID
    animal_id: UUID
    service_date: date
    pregnancy_status: str
    sire_catalog_id: UUID | None = None
    technician: str | None = None
    created_at: object = None


@dataclass(slots=True)
class Calving:
    animal_id: UUID
    day: date
    lactation_id: UUID | None = None
    end_date: date | None = None
    number: int = 0


@dataclass(slots=True)
class HerdCow:
    id: UUID
    sex: str | None
    status_code: str | None = None
    left_on: date | None = None  # disposition day (left the herd)


@dataclass(slots=True)
class Rate:
    key: str | None
    label: str
    services: int = 0
    confirmed: int = 0

    @property
    def rate_pct(self) -> float | None:
        return round(self.confirmed / self.services * 100, 1) if self.services else None


@dataclass(slots=True)
class Cycle:
    start: date
    end: date
    eligible: int = 0
    bred: int = 0
    pregnant: int = 0
    counts_for_pr: bool = True


@dataclass(slots=True)
class ExtendedKPIs:
    calving_intervals: list[int] = field(default_factory=list)
    days_open: list[int] = field(default_factory=list)
    resolved_services: int = 0
    confirmed_services: int = 0
    by_sire: list[Rate] = field(default_factory=list)
    by_technician: list[Rate] = field(default_factory=list)
    cycles: list[Cycle] = field(default_factory=list)

    @staticmethod
    def _avg(values: list[int]) -> float | None:
        return round(sum(values) / len(values), 1) if values else None

    @property
    def calving_interval_avg(self) -> float | None:
        return self._avg(self.calving_intervals)

    @property
    def days_open_avg(self) -> float | None:
        return self._avg(self.days_open)

    @property
    def services_per_conception(self) -> float | None:
        if not self.confirmed_services:
            return None
        return round(self.resolved_services / self.confirmed_services, 2)

    @property
    def conception_rate_pct(self) -> float | None:
        if not self.resolved_services:
            return None
        return round(self.confirmed_services / self.resolved_services * 100, 1)

    @property
    def eligible_total(self) -> int:
        return sum(c.eligible for c in self.cycles)

    @property
    def bred_total(self) -> int:
        return sum(c.bred for c in self.cycles)

    @property
    def heat_detection_rate_pct(self) -> float | None:
        e = self.eligible_total
        return round(self.bred_total / e * 100, 1) if e else None

    @property
    def pr_eligible_total(self) -> int:
        return sum(c.eligible for c in self.cycles if c.counts_for_pr)

    @property
    def pregnant_total(self) -> int:
        return sum(c.pregnant for c in self.cycles if c.counts_for_pr)

    @property
    def pregnancy_rate_pct(self) -> float | None:
        e = self.pr_eligible_total
        return round(self.pregnant_total / e * 100, 1) if e else None


def _in(day: date, date_from: date, date_to: date) -> bool:
    return date_from <= day <= date_to


def calving_intervals(calvings: Iterable[Calving], date_from: date, date_to: date) -> list[int]:
    by_cow: dict[UUID, list[date]] = {}
    for c in calvings:
        by_cow.setdefault(c.animal_id, []).append(c.day)
    out = []
    for days in by_cow.values():
        days = sorted(set(days))
        for prev, cur in zip(days, days[1:], strict=False):
            if _in(cur, date_from, date_to):
                out.append((cur - prev).days)
    return out


def days_open(
    calvings: Iterable[Calving], services: Iterable[Service], date_from: date, date_to: date
) -> list[int]:
    calv_by_cow: dict[UUID, list[date]] = {}
    for c in calvings:
        calv_by_cow.setdefault(c.animal_id, []).append(c.day)
    conf_by_cow: dict[UUID, list[date]] = {}
    for s in services:
        if s.pregnancy_status == "CONFIRMED":
            conf_by_cow.setdefault(s.animal_id, []).append(s.service_date)
    out = []
    for cow, days in calv_by_cow.items():
        days = sorted(set(days))
        confirmed = sorted(conf_by_cow.get(cow, []))
        for i, calving in enumerate(days):
            nxt = days[i + 1] if i + 1 < len(days) else None
            conception = next(
                (d for d in confirmed if d > calving and (nxt is None or d < nxt)), None
            )
            if conception is None and nxt is not None:
                conception = nxt - timedelta(days=GESTATION_DAYS)
            if conception is None or conception <= calving:
                continue
            if _in(conception, date_from, date_to):
                out.append((conception - calving).days)
    return out


def _norm_tech(name: str | None) -> tuple[str | None, str]:
    clean = " ".join((name or "").split())
    if not clean:
        return None, NO_TECHNICIAN
    return clean.lower(), clean


def conception_by(
    services: Iterable[Service], sire_names: dict[UUID, str]
) -> tuple[list[Rate], list[Rate]]:
    sires: dict[str | None, Rate] = {}
    techs: dict[str | None, Rate] = {}
    for s in services:
        key = str(s.sire_catalog_id) if s.sire_catalog_id else None
        label = sire_names.get(s.sire_catalog_id, "Toro desconocido") if key else NO_SIRE
        sire = sires.setdefault(key, Rate(key=key, label=label))
        tkey, tlabel = _norm_tech(s.technician)
        tech = techs.setdefault(tkey, Rate(key=tkey, label=tlabel))
        for r in (sire, tech):
            r.services += 1
            r.confirmed += 1 if s.pregnancy_status == "CONFIRMED" else 0

    def order(rates):
        return sorted(rates.values(), key=lambda r: (-r.services, r.label.lower()))

    return order(sires), order(techs)


def _current_service(services: list[Service], on_date: date) -> ServiceInfo | None:
    past = [s for s in services if s.service_date <= on_date]
    if not past:
        return None
    s = max(past, key=lambda s: (s.service_date, str(s.created_at or ""), str(s.id)))
    return ServiceInfo(id=s.id, service_date=s.service_date, pregnancy_status=s.pregnancy_status)


def heat_cycles(
    cows: Iterable[HerdCow],
    calvings: Iterable[Calving],
    services: Iterable[Service],
    date_from: date,
    date_to: date,
    today: date,
    vwp_days: int = DEFAULT_VWP_DAYS,
) -> list[Cycle]:
    from src.domain.models.lactation import Lactation

    lacs: dict[UUID, list] = {}
    for c in calvings:
        lacs.setdefault(c.animal_id, []).append(
            Lactation(
                id=c.lactation_id or c.animal_id,
                tenant_id=c.animal_id,
                animal_id=c.animal_id,
                number=c.number,
                start_date=c.day,
                end_date=c.end_date,
                status="closed" if c.end_date else "open",
            )
        )
    svc: dict[UUID, list[Service]] = {}
    for s in services:
        svc.setdefault(s.animal_id, []).append(s)

    cows = [c for c in cows if (c.sex or "").upper() == "FEMALE"]
    cycles = []
    start = date_from
    while start + timedelta(days=CYCLE_DAYS - 1) <= date_to:
        end = start + timedelta(days=CYCLE_DAYS - 1)
        cycle = Cycle(
            start=start,
            end=end,
            counts_for_pr=end <= today - timedelta(days=PREGNANCY_CHECK_DAYS),
        )
        for cow in cows:
            if cow.left_on is not None and cow.left_on <= start:
                continue
            st = derive_herd_status(
                animal_id=cow.id,
                on_date=start,
                sex=cow.sex,
                # Her state on that past day comes only from the dated records
                # (lactations, services and their results). Today's status code
                # (PREGNANT_*, DRY, SOLD...) says nothing about an old cycle and
                # would drop cows that got pregnant later from the denominator.
                status_code=None,
                lactations=lacs.get(cow.id, []),
                service=_current_service(svc.get(cow.id, []), start),
            )
            if not st.in_milk or st.pregnant:
                continue
            if st.days_in_milk is None or st.days_in_milk < vwp_days:
                continue
            cycle.eligible += 1
            in_cycle = [s for s in svc.get(cow.id, []) if start <= s.service_date <= end]
            if in_cycle:
                cycle.bred += 1
                if any(s.pregnancy_status == "CONFIRMED" for s in in_cycle):
                    cycle.pregnant += 1
        cycles.append(cycle)
        start = end + timedelta(days=1)
    return cycles


def compute_extended_kpis(
    *,
    cows: list[HerdCow],
    calvings: list[Calving],
    services: list[Service],
    sire_names: dict[UUID, str],
    date_from: date,
    date_to: date,
    today: date,
    vwp_days: int = DEFAULT_VWP_DAYS,
) -> ExtendedKPIs:
    in_range = [
        s
        for s in services
        if _in(s.service_date, date_from, date_to) and s.pregnancy_status in RESOLVED
    ]
    by_sire, by_tech = conception_by(in_range, sire_names)
    return ExtendedKPIs(
        calving_intervals=calving_intervals(calvings, date_from, date_to),
        days_open=days_open(calvings, services, date_from, date_to),
        resolved_services=len(in_range),
        confirmed_services=sum(1 for s in in_range if s.pregnancy_status == "CONFIRMED"),
        by_sire=by_sire,
        by_technician=by_tech,
        cycles=heat_cycles(cows, calvings, services, date_from, date_to, today, vwp_days),
    )


async def load_extended_kpis(
    uow, tenant_id: UUID, date_from: date, date_to: date, today: date, vwp_days: int
) -> ExtendedKPIs:
    """Loads the herd in four queries and computes the KPIs."""
    from src.domain.models.animal_status import INACTIVE_STATUS_CODES

    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    code_by_id = {s.id: s.code for s in statuses}
    animals = await uow.animals.list(tenant_id)
    cows = []
    for a in animals:
        code = code_by_id.get(a.status_id) if a.status_id else None
        # Sold / dead cows still count for the cycles before they left.
        cows.append(
            HerdCow(
                id=a.id,
                sex=a.sex,
                status_code=None if code in INACTIVE_STATUS_CODES else code,
                left_on=local_date(a.disposition_at) if a.disposition_at else None,
            )
        )
    lactations = await uow.lactations.list_started_by(tenant_id, date_to)
    calvings = [
        Calving(
            animal_id=lac.animal_id,
            day=lac.start_date,
            lactation_id=lac.id,
            end_date=lac.end_date,
            number=lac.number,
        )
        for lac in lactations
    ]
    raw = await uow.inseminations.list_services_up_to(tenant_id, date_to)
    services = [
        Service(
            id=i.id,
            animal_id=i.animal_id,
            service_date=local_date(i.service_date),
            pregnancy_status=i.pregnancy_status,
            sire_catalog_id=i.sire_catalog_id,
            technician=i.technician,
            created_at=i.created_at,
        )
        for i in raw
    ]
    sires = await uow.sire_catalog.list(tenant_id, active_only=False)
    return compute_extended_kpis(
        cows=cows,
        calvings=calvings,
        services=services,
        sire_names={s.id: s.name for s in sires},
        date_from=date_from,
        date_to=date_to,
        today=today,
        vwp_days=vwp_days,
    )
