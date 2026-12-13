"""What has to be done on the farm on a day ("Hoy"), computed live.

`build_today` loads the herd with a handful of batch queries and turns it
into sections with stable keys (in this order):

| key               | what                                                       |
|-------------------|------------------------------------------------------------|
| milking_pending   | cows milked in a shift in the last 7 days, not yet recorded |
| pregnancy_checks  | current service PENDING and >= 35 days old (overdue too)   |
| dry_off           | pregnant cows in milk with dry-off date <= D + 7           |
| calving_soon      | pregnant, expected calving in [D - 30, D + 15]             |
| heat_expected     | service PENDING, 18-24 days old (return to heat)           |
| withdrawals       | animals in milk withdrawal on D                            |
| open_too_long     | VACIA (open, not served) with more than 60 days in milk    |
| protocols_due     | protocol applications and vaccine doses due by D + 7       |
| production_drop   | 3-day average < 80 % of the previous 14 days               |
| udder             | latest udder tests INFECTADA or CRONICA                    |
| heifers_ready     | NOVILLA aged >= min months and weighing >= min kg (farm    |
|                   | settings, 15 months / 350 kg); never weighed: age only     |
| scale_unsynced    | active scale not seen for more than 24 hours               |
| not_gaining       | growing animal gaining less than the farm's minimum ADG    |
|                   | between its last two weighings (services/growth)           |
| ready_for_sale    | growing animal whose last weight reaches the farm's sale   |
|                   | weight (only when the farm sets one)                       |

Item severity (the section takes the worst of its items):
- milking_pending: warning; critical when the day is over (D < today) or
  after 20:00 of today.
- pregnancy_checks: warning; critical from 60 days since the service.
- dry_off: warning; critical when the dry-off date has passed.
- calving_soon: info; warning within 7 days; critical when overdue.
- heat_expected: info.
- withdrawals: warning.
- open_too_long: warning; critical above 120 days in milk.
- protocols_due: info when upcoming, warning on the day, critical overdue.
- production_drop: warning; critical below 60 %.
- udder: warning (INFECTADA); critical (CRONICA).
- heifers_ready: info.
- scale_unsynced: warning.
- not_gaining: warning; critical when it lost weight.
- ready_for_sale: info.
Empty sections are returned too (count 0, severity info).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from src.application.services.growth import growth_by_animal
from src.application.services.health_protocols import (
    age_in_months,
    compute_due,
    last_application_by_protocol,
)
from src.application.services.herd_status import AnimalHerdStatus, ReproStatus, load_herd_status
from src.application.services.milk_productions import SHIFT_STARTS_LOCAL
from src.application.services.production_drop import (
    daily_liters,
    daily_shift_counts,
    detect_production_drops,
)
from src.application.services.production_drop import (
    window as drop_window,
)
from src.application.services.udder_health import AnimalUdderStatus, load_udder_status
from src.application.services.weights import (
    DEFAULT_MIN_BREEDING_WEIGHT_KG,
    breeding_readiness,
    breeding_settings,
    stats_by_animal,
)
from src.domain.models.animal import Animal
from src.domain.models.animal_status import INACTIVE_STATUS_CODES
from src.domain.models.udder_test import UdderStatus
from src.utils.datetime_tz import DEFAULT_TZ, local_date

SEVERITY_ORDER = {"info": 0, "warning": 1, "critical": 2}

SECTION_TITLES: dict[str, str] = {
    "milking_pending": "Ordeño pendiente",
    "pregnancy_checks": "Chequeos de preñez",
    "dry_off": "Por secar",
    "calving_soon": "Partos próximos",
    "heat_expected": "Celos esperados",
    "withdrawals": "En retiro de leche",
    "open_too_long": "Vacías con muchos días en leche",
    "protocols_due": "Vacunas y protocolos",
    "production_drop": "Caída de producción",
    "udder": "Ubre (mastitis)",
    "heifers_ready": "Vaconas listas para servir",
    "scale_unsynced": "Balanza sin sincronizar",
    "not_gaining": "Sin ganar peso",
    "ready_for_sale": "Listos para venta",
}
SECTION_KEYS = tuple(SECTION_TITLES)

SHIFT_LABELS = {"AM": "Mañana", "PM": "Tarde"}
MILKING_LOOKBACK_DAYS = 7
PM_SHIFT_STARTS = SHIFT_STARTS_LOCAL["PM"]
MILKING_LATE = time(20, 0)
PREGNANCY_CHECK_DAYS = 35
PREGNANCY_CHECK_LATE_DAYS = 60
DRY_OFF_AHEAD_DAYS = 7
CALVING_AHEAD_DAYS = 15
CALVING_OVERDUE_DAYS = 30
HEAT_WINDOW = (18, 24)
OPEN_DAYS = 60
OPEN_DAYS_CRITICAL = 120
PROTOCOL_AHEAD_DAYS = 7
#: Udder problems show in Hoy only when the last test is this recent.
UDDER_RECENT_DAYS = 90
#: Vaccine doses due up to this many days ago and not given still show (overdue).
OVERDUE_DOSE_DAYS = 60
HEIFER_READY_MONTHS = 15
SCALE_STALE = timedelta(hours=24)


@dataclass(slots=True)
class TodayItem:
    detail: str
    severity: str = "info"
    animal_id: UUID | None = None
    tag: str | None = None
    name: str | None = None
    due_date: date | None = None
    #: Days until `due_date` (negative = overdue) or the count the detail names.
    days: int | None = None
    insemination_id: UUID | None = None
    record_id: UUID | None = None
    protocol_id: UUID | None = None
    udder_test_id: UUID | None = None
    lactation_id: UUID | None = None
    device_id: UUID | None = None
    shift: str | None = None

    @property
    def label(self) -> str:
        """`tag nombre` (or the device name)."""
        return " ".join(x.strip() for x in (self.tag, self.name) if x and x.strip()) or "—"


@dataclass(slots=True)
class TodaySection:
    key: str
    items: list[TodayItem] = field(default_factory=list)

    @property
    def title(self) -> str:
        return SECTION_TITLES[self.key]

    @property
    def count(self) -> int:
        return len(self.items)

    @property
    def severity(self) -> str:
        return max((i.severity for i in self.items), key=SEVERITY_ORDER.__getitem__, default="info")


def _ddmm(d: date) -> str:
    return d.strftime("%d/%m")


def _item(animal: Animal, detail: str, severity: str, **kw) -> TodayItem:
    return TodayItem(
        detail=detail,
        severity=severity,
        animal_id=animal.id,
        tag=animal.tag,
        name=animal.name,
        **kw,
    )


# --- Pure section builders (unit-tested) -------------------------------------


def milking_pending(
    animals: dict[UUID, Animal],
    herd: dict[UUID, AnimalHerdStatus],
    productions: list,
    on_date: date,
    now: datetime,
) -> list[TodayItem]:
    """Cows expected in each shift that have no production on `on_date`.

    Expected = milked in that shift in the 7 days before, still active and not
    dry. A shift counts once it started (AM always, PM from 14:00) — every
    shift of a past day counts.
    """
    local_now = now.astimezone(DEFAULT_TZ)
    today = local_now.date()
    if on_date > today:
        return []
    late = on_date < today or local_now.time() >= MILKING_LATE
    since = on_date - timedelta(days=MILKING_LOOKBACK_DAYS)
    expected: dict[str, set[UUID]] = {}
    done: dict[str, set[UUID]] = {}
    for p in productions:
        if p.animal_id is None:
            continue
        if since <= p.date < on_date:
            expected.setdefault(p.shift, set()).add(p.animal_id)
        elif p.date == on_date:
            done.setdefault(p.shift, set()).add(p.animal_id)
    items: list[TodayItem] = []
    for shift in sorted(expected):
        if shift == "PM" and on_date == today and local_now.time() < PM_SHIFT_STARTS:
            continue
        label = SHIFT_LABELS.get(shift, shift)
        for aid in expected[shift] - done.get(shift, set()):
            animal = animals.get(aid)
            st = herd.get(aid)
            if (
                animal is None
                or st is None
                or st.repro_status
                in (
                    ReproStatus.SECA,
                    ReproStatus.DESCARTE,
                )
            ):
                continue
            items.append(
                _item(
                    animal,
                    f"Sin registro de leche · {label}",
                    "critical" if late else "warning",
                    due_date=on_date,
                    shift=shift,
                )
            )
    items.sort(key=lambda i: (i.shift or "", i.tag or ""))
    return items


def reproduction_sections(
    animals: dict[UUID, Animal],
    herd: dict[UUID, AnimalHerdStatus],
    on_date: date,
) -> dict[str, list[TodayItem]]:
    out: dict[str, list[TodayItem]] = {
        k: []
        for k in ("pregnancy_checks", "dry_off", "calving_soon", "heat_expected", "open_too_long")
    }
    for aid, st in herd.items():
        animal = animals.get(aid)
        if animal is None or st.repro_status in (None, ReproStatus.DESCARTE):
            continue
        pending = st.last_service_status == "PENDING" and st.days_since_service is not None
        if pending and st.days_since_service >= PREGNANCY_CHECK_DAYS:
            out["pregnancy_checks"].append(
                _item(
                    animal,
                    f"Servida hace {st.days_since_service} días, sin diagnóstico",
                    "critical" if st.days_since_service >= PREGNANCY_CHECK_LATE_DAYS else "warning",
                    due_date=st.last_service_date + timedelta(days=PREGNANCY_CHECK_DAYS),
                    days=st.days_since_service,
                    insemination_id=st.last_service_id,
                )
            )
        if pending and HEAT_WINDOW[0] <= st.days_since_service <= HEAT_WINDOW[1]:
            out["heat_expected"].append(
                _item(
                    animal,
                    f"Servida el {_ddmm(st.last_service_date)} · observar celo",
                    "info",
                    due_date=st.next_heat_date,
                    days=(st.next_heat_date - on_date).days,
                    insemination_id=st.last_service_id,
                )
            )
        if st.pregnant and st.in_milk and st.dry_off_date is not None:
            days = (st.dry_off_date - on_date).days
            if days <= DRY_OFF_AHEAD_DAYS:
                when = f"vencido hace {-days} días" if days < 0 else f"el {_ddmm(st.dry_off_date)}"
                out["dry_off"].append(
                    _item(
                        animal,
                        f"Secar {when} · parto {_ddmm(st.expected_calving_date)}",
                        "critical" if days < 0 else "warning",
                        due_date=st.dry_off_date,
                        days=days,
                        insemination_id=st.last_service_id,
                        lactation_id=st.lactation_id,
                    )
                )
        if st.pregnant and st.expected_calving_date is not None:
            days = (st.expected_calving_date - on_date).days
            if -CALVING_OVERDUE_DAYS <= days <= CALVING_AHEAD_DAYS:
                if days < 0:
                    detail, sev = f"Parto atrasado {-days} días", "critical"
                else:
                    detail = f"Parto esperado el {_ddmm(st.expected_calving_date)}"
                    sev = "warning" if days <= 7 else "info"
                out["calving_soon"].append(
                    _item(
                        animal,
                        detail,
                        sev,
                        due_date=st.expected_calving_date,
                        days=days,
                        insemination_id=st.last_service_id,
                    )
                )
        if (
            st.repro_status == ReproStatus.VACIA
            and st.days_in_milk is not None
            and st.days_in_milk > OPEN_DAYS
        ):
            out["open_too_long"].append(
                _item(
                    animal,
                    f"{st.days_in_milk} días en leche sin servicio",
                    "critical" if st.days_in_milk > OPEN_DAYS_CRITICAL else "warning",
                    days=st.days_in_milk,
                    lactation_id=st.lactation_id,
                )
            )
    out["pregnancy_checks"].sort(key=lambda i: -(i.days or 0))
    out["dry_off"].sort(key=lambda i: i.days)
    out["calving_soon"].sort(key=lambda i: i.days)
    out["heat_expected"].sort(key=lambda i: i.days)
    out["open_too_long"].sort(key=lambda i: -(i.days or 0))
    return out


def withdrawal_items(animals: dict[UUID, Animal], records, on_date: date) -> list[TodayItem]:
    best = {}
    for r in records:
        if r.animal_id in animals and r.withdrawal_until is not None:
            cur = best.get(r.animal_id)
            if cur is None or r.withdrawal_until > cur.withdrawal_until:
                best[r.animal_id] = r
    items = []
    for aid, r in best.items():
        what = r.medication or r.vaccine_name or ""
        days = (r.withdrawal_until - on_date).days
        detail = f"Retiro hasta el {_ddmm(r.withdrawal_until)}"
        if days == 0:
            detail = "Último día de retiro"
        items.append(
            _item(
                animals[aid],
                f"{detail} · {what}" if what else detail,
                "warning",
                due_date=r.withdrawal_until,
                days=days,
                record_id=r.id,
            )
        )
    items.sort(key=lambda i: (i.days, i.tag or ""))
    return items


def protocol_items(due, vaccinations, animals: dict[UUID, Animal], on_date: date):
    items = []
    for d in due:
        if d.animal.id not in animals:
            continue
        days = d.days_until(on_date)
        sev = {"OVERDUE": "critical", "DUE": "warning"}.get(d.status, "info")
        if d.first_time:
            when = "nunca aplicado"
        elif days < 0:
            when = f"vencido hace {-days} días"
        elif days == 0:
            when = "hoy"
        else:
            when = f"el {_ddmm(d.due_date)}"
        items.append(
            _item(
                d.animal,
                f"{d.protocol.name} · {when}",
                sev,
                due_date=d.due_date,
                days=days,
                protocol_id=d.protocol.id,
            )
        )
    for r in vaccinations:
        animal = animals.get(r.animal_id)
        if animal is None:
            continue
        days = (r.next_dose_date - on_date).days
        sev = "critical" if days < 0 else ("warning" if days == 0 else "info")
        items.append(
            _item(
                animal,
                f"{r.vaccine_name or 'Vacuna'} · "
                + (
                    f"dosis atrasada desde el {_ddmm(r.next_dose_date)}"
                    if days < 0
                    else f"próxima dosis el {_ddmm(r.next_dose_date)}"
                ),
                sev,
                due_date=r.next_dose_date,
                days=days,
                record_id=r.id,
            )
        )
    items.sort(key=lambda i: (i.days, i.tag or ""))
    return items


def drop_items(animals, herd, productions, on_date: date) -> list[TodayItem]:
    items = []
    productions = list(productions)
    drops = detect_production_drops(
        daily_liters(productions), on_date, daily_shift_counts(productions)
    )
    for drop in drops:
        animal = animals.get(drop.animal_id)
        st = herd.get(drop.animal_id)
        if (
            animal is None
            or st is None
            or st.repro_status
            in (
                ReproStatus.SECA,
                ReproStatus.DESCARTE,
            )
        ):
            continue
        items.append(
            _item(
                animal,
                f"{drop.recent_avg:.1f} L/día (3 días) vs {drop.baseline_avg:.1f} L/día "
                f"(14 días), {drop.change_pct} %",
                "critical" if drop.ratio < 0.6 else "warning",
                days=drop.change_pct,
                lactation_id=st.lactation_id,
            )
        )
    return items


def udder_items(
    animals, udder: dict[UUID, AnimalUdderStatus], on_date: date | None = None
) -> list[TodayItem]:
    """INFECTADA / CRONICA cows whose last test is recent (≤ 90 days before D).

    An old positive test with no later one is a forgotten follow-up, not a task
    for today: it would otherwise stay in Hoy forever.
    """
    items = []
    since = on_date - timedelta(days=UDDER_RECENT_DAYS) if on_date else None
    for aid, u in udder.items():
        animal = animals.get(aid)
        if animal is None or u.classification not in (UdderStatus.INFECTADA, UdderStatus.CRONICA):
            continue
        if since is not None and u.last_test.tested_on < since:
            continue
        quarters = ", ".join(u.last_test.positive_quarters) or "CCS alto"
        label = "Crónica" if u.classification == UdderStatus.CRONICA else "Infectada"
        items.append(
            _item(
                animal,
                f"{label} · {quarters} ({_ddmm(u.last_test.tested_on)})",
                "critical" if u.classification == UdderStatus.CRONICA else "warning",
                due_date=u.last_test.tested_on,
                udder_test_id=u.last_test.id,
            )
        )
    items.sort(key=lambda i: (-SEVERITY_ORDER[i.severity], i.tag or ""))
    return items


def heifer_items(
    animals,
    herd,
    on_date: date,
    weights: dict | None = None,
    min_months: int = HEIFER_READY_MONTHS,
    min_weight_kg=DEFAULT_MIN_BREEDING_WEIGHT_KG,
) -> list[TodayItem]:
    """NOVILLA ready to breed: age >= min and last weight >= min (or, never
    weighed, by age alone with a note). `weights` = {animal_id: WeightStats}."""
    items = []
    weights = weights or {}
    for aid, st in herd.items():
        animal = animals.get(aid)
        if animal is None or st.repro_status != ReproStatus.NOVILLA or animal.birth_date is None:
            continue
        months = age_in_months(animal.birth_date, on_date)
        stats = weights.get(aid)
        kg = stats.last_weight_kg if stats else None
        r = breeding_readiness(months, kg, min_months, min_weight_kg)
        if not r.ready:
            continue
        if kg is None:
            detail = f"{months} meses, sin servicio (sin peso registrado)"
        else:
            detail = f"{months} meses, {kg:.0f} kg, sin servicio"
        items.append(_item(animal, detail, "info", days=months))
    items.sort(key=lambda i: -(i.days or 0))
    return items


def scale_items(devices, now: datetime) -> list[TodayItem]:
    items = []
    for d in devices:
        if not d.is_active or d.last_seen_at is None:
            continue
        seen = d.last_seen_at if d.last_seen_at.tzinfo else d.last_seen_at.replace(tzinfo=UTC)
        if now - seen <= SCALE_STALE:
            continue
        days = (now - seen).days
        items.append(
            TodayItem(
                detail=f"Última sincronización el {_ddmm(local_date(seen))} (hace {days} días)",
                severity="warning",
                name=d.name,
                due_date=local_date(seen),
                days=days,
                device_id=d.id,
            )
        )
    items.sort(key=lambda i: -(i.days or 0))
    return items


def growth_items(animals, growth, on_date: date) -> tuple[list[TodayItem], list[TodayItem]]:
    """(not_gaining, ready_for_sale) from services/growth.growth_by_animal."""
    slow, ready = [], []
    for aid, g in growth.items():
        animal = animals.get(aid)
        st = g.stats
        if animal is None or st is None or st.last is None:
            continue
        kg = st.last_weight_kg
        if g.projection.not_gaining:
            adg = st.adg_last or 0
            slow.append(
                _item(
                    animal,
                    f"{adg * 1000:+.0f} g/día entre los últimos pesajes ({kg:.0f} kg el "
                    f"{_ddmm(st.last.date)})",
                    "critical" if adg < 0 else "warning",
                    due_date=st.last.date,
                    days=(on_date - st.last.date).days,
                )
            )
        if g.projection.ready_for_sale:
            ready.append(
                _item(
                    animal,
                    f"{kg:.0f} kg el {_ddmm(st.last.date)}",
                    "info",
                    due_date=st.last.date,
                    days=int(kg),
                )
            )
    slow.sort(key=lambda i: (-SEVERITY_ORDER[i.severity], i.tag or ""))
    ready.sort(key=lambda i: -(i.days or 0))
    return slow, ready


# --- Loader -------------------------------------------------------------------


@dataclass(slots=True)
class TodayResult:
    date: date
    sections: list[TodaySection]
    productions: list  # productions of [D - 16, D] (reused by the daily summary)

    def section(self, key: str) -> TodaySection:
        return next(s for s in self.sections if s.key == key)


async def build_today(uow, tenant_id: UUID, on_date: date, now: datetime | None = None):
    """All the sections of `on_date`, with ~12 batch queries for the whole herd."""
    now = now or datetime.now(UTC)
    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    code_by_id = {s.id: s.code for s in statuses}
    inactive = {s.id for s in statuses if s.code in INACTIVE_STATUS_CODES}
    herd_animals = await uow.animals.list(tenant_id, is_active=True)
    herd_animals = [
        a for a in herd_animals if a.disposition_at is None and a.status_id not in inactive
    ]
    animals = {a.id: a for a in herd_animals}
    herd = await load_herd_status(
        uow, tenant_id, herd_animals, on_date, status_code_by_id=code_by_id
    )

    first_day, _ = drop_window(on_date)
    first_day = min(first_day, on_date - timedelta(days=MILKING_LOOKBACK_DAYS))
    productions = await uow.milk_productions.list(
        tenant_id, date_from=first_day, date_to=on_date, animal_id=None
    )
    withdrawals = await uow.health_records.get_active_withdrawals(tenant_id, on_date)

    protocols = await uow.health_protocols.list(tenant_id, active=True)
    due = []
    if protocols:
        rows = await uow.health_protocols.last_applications(tenant_id, protocols)
        due = compute_due(
            protocols,
            herd_animals,
            last_application_by_protocol(protocols, rows),
            on_date,
            PROTOCOL_AHEAD_DAYS,
        )
    vaccinations = await _pending_vaccine_doses(uow, tenant_id, on_date)
    udder = await load_udder_status(uow, tenant_id, on_date=on_date)
    devices = await uow.scale_devices.list_for_tenant(tenant_id)
    min_months, min_kg = await breeding_settings(uow, tenant_id)
    heifer_ids = [aid for aid, st in herd.items() if st.repro_status == ReproStatus.NOVILLA]
    heifer_weights = stats_by_animal(
        await uow.animal_weights.list(tenant_id, animal_ids=heifer_ids), on_date
    )

    growth = await growth_by_animal(uow, tenant_id, herd_animals, on_date, herd)
    not_gaining, ready_for_sale = growth_items(animals, growth, on_date)

    repro = reproduction_sections(animals, herd, on_date)
    by_key = {
        "milking_pending": milking_pending(animals, herd, productions, on_date, now),
        **repro,
        "withdrawals": withdrawal_items(animals, withdrawals, on_date),
        "protocols_due": protocol_items(due, vaccinations, animals, on_date),
        "production_drop": drop_items(animals, herd, productions, on_date),
        "udder": udder_items(animals, udder, on_date),
        "heifers_ready": heifer_items(animals, herd, on_date, heifer_weights, min_months, min_kg),
        "scale_unsynced": scale_items(devices, now),
        "not_gaining": not_gaining,
        "ready_for_sale": ready_for_sale,
    }
    sections = [TodaySection(key, by_key[key]) for key in SECTION_KEYS]
    return TodayResult(date=on_date, sections=sections, productions=productions)


async def _pending_vaccine_doses(uow, tenant_id: UUID, on_date: date):
    """Next doses due in [D - 60, D + 7] not given since (records without protocol)."""
    upcoming = await uow.health_records.get_upcoming_vaccinations(
        tenant_id, days_ahead=PROTOCOL_AHEAD_DAYS, on_date=on_date, days_back=OVERDUE_DOSE_DAYS
    )
    upcoming = [r for r in upcoming if r.protocol_id is None]
    if not upcoming:
        return []
    given, _ = await uow.health_records.list_for_tenant(
        tenant_id,
        event_type="VACCINATION",
        date_from=min(local_date(v.occurred_at) for v in upcoming),
        limit=10_000,
    )

    def norm(s):
        return (s or "").strip().lower()

    return [
        r
        for r in upcoming
        if not any(
            g.animal_id == r.animal_id
            and g.id != r.id
            and g.occurred_at > r.occurred_at
            and norm(g.vaccine_name) == norm(r.vaccine_name)
            for g in given
        )
    ]
