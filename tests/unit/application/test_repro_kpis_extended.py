from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

from src.application.services.repro_kpis import (
    Calving,
    HerdCow,
    Service,
    calving_intervals,
    compute_extended_kpis,
    days_open,
    heat_cycles,
)

D0 = date(2026, 1, 1)


def svc(cow, day, status, sire=None, tech=None):
    return Service(
        id=uuid4(),
        animal_id=cow,
        service_date=day,
        pregnancy_status=status,
        sire_catalog_id=sire,
        technician=tech,
    )


def test_calving_interval_counts_second_calving_inside_range():
    a, b = uuid4(), uuid4()
    calvings = [
        Calving(a, date(2025, 1, 10)),
        Calving(a, date(2026, 1, 5)),  # 360 days
        Calving(b, date(2025, 3, 1)),
        Calving(b, date(2026, 4, 1)),  # 396 days
        Calving(b, date(2024, 2, 1)),  # previous interval out of range
    ]
    assert sorted(calving_intervals(calvings, D0, date(2026, 12, 31))) == [360, 396]


def test_days_open_uses_first_confirmed_service_then_next_calving_fallback():
    a, b = uuid4(), uuid4()
    calvings = [Calving(a, date(2026, 1, 1)), Calving(b, date(2025, 1, 1)), Calving(b, D0)]
    services = [
        svc(a, date(2026, 2, 20), "OPEN"),
        svc(a, date(2026, 3, 30), "CONFIRMED"),  # 88 days open
    ]
    # b: no confirmed service, calved again on 2026-01-01 -> conceived 283 days before
    out = days_open(calvings, services, date(2025, 1, 1), date(2026, 12, 31))
    assert sorted(out) == sorted([88, (D0 - timedelta(days=283) - date(2025, 1, 1)).days])


def test_services_per_conception_and_rates_by_sire_and_technician():
    cow = uuid4()
    s1, s2 = uuid4(), uuid4()
    services = [
        svc(cow, date(2026, 2, 1), "OPEN", s1, "Juan"),
        svc(cow, date(2026, 2, 22), "LOST", s1, " juan "),
        svc(cow, date(2026, 3, 15), "CONFIRMED", s2, None),
        svc(cow, date(2026, 4, 5), "PENDING", s2, "Pedro"),  # unresolved: ignored
    ]
    k = compute_extended_kpis(
        cows=[],
        calvings=[],
        services=services,
        sire_names={s1: "Toro A", s2: "Toro B"},
        date_from=D0,
        date_to=date(2026, 6, 30),
        today=date(2026, 12, 1),
    )
    assert k.resolved_services == 3 and k.confirmed_services == 1
    assert k.services_per_conception == 3.0
    assert k.conception_rate_pct == 33.3
    by_sire = {r.label: (r.services, r.confirmed, r.rate_pct) for r in k.by_sire}
    assert by_sire == {"Toro A": (2, 0, 0.0), "Toro B": (1, 1, 100.0)}
    by_tech = {r.label: (r.services, r.confirmed) for r in k.by_technician}
    assert by_tech == {"Juan": (2, 0), "Sin registrar": (1, 1)}


def test_heat_detection_and_pregnancy_rate_per_21_day_cycle():
    a, b, c, heifer = uuid4(), uuid4(), uuid4(), uuid4()
    cows = [
        HerdCow(a, "FEMALE", "LACTATING"),
        HerdCow(b, "FEMALE", "LACTATING"),
        HerdCow(c, "FEMALE", "LACTATING"),
        HerdCow(heifer, "FEMALE", "HEIFER"),
    ]
    calvings = [
        Calving(a, date(2025, 10, 1)),  # DIM 92 at D0: eligible
        Calving(b, date(2025, 10, 1)),
        Calving(c, date(2025, 12, 20)),  # DIM 12 at D0: before VWP
    ]
    services = [
        svc(a, date(2026, 1, 5), "CONFIRMED"),  # bred + pregnant in cycle 1
        svc(b, date(2026, 1, 30), "OPEN"),  # bred in cycle 2
    ]
    cycles = heat_cycles(cows, calvings, services, D0, date(2026, 2, 11), date(2026, 12, 1))
    # cycle 1 (Jan 1): a and b eligible, c at 12 DIM is not; a served and conceived.
    # cycle 2 (Jan 22): a is pregnant, c at 33 DIM; only b, served (open).
    assert [(c.eligible, c.bred, c.pregnant) for c in cycles] == [(2, 1, 1), (1, 1, 0)]
    k = compute_extended_kpis(
        cows=cows,
        calvings=calvings,
        services=services,
        sire_names={},
        date_from=D0,
        date_to=date(2026, 2, 11),
        today=date(2026, 12, 1),
    )
    assert k.heat_detection_rate_pct == 66.7
    assert k.pregnancy_rate_pct == 33.3


def test_recent_cycles_do_not_count_for_pregnancy_rate():
    a = uuid4()
    cycles = heat_cycles(
        [HerdCow(a, "FEMALE", "LACTATING")],
        [Calving(a, date(2025, 10, 1))],
        [],
        D0,
        date(2026, 1, 21),
        today=date(2026, 2, 1),
    )
    assert len(cycles) == 1 and cycles[0].counts_for_pr is False


def test_past_cycles_ignore_the_current_status():
    """A cow that is pregnant and dry today was open and in milk back then."""
    a = uuid4()
    cows = [HerdCow(a, "FEMALE", "PREGNANT_DRY")]
    calvings = [Calving(a, date(2025, 10, 1), end_date=date(2026, 8, 1))]
    services = [svc(a, date(2026, 1, 30), "CONFIRMED")]
    cycles = heat_cycles(cows, calvings, services, D0, date(2026, 2, 11), date(2026, 12, 1))
    # Cycle 1: open, in milk, not served. Cycle 2: served and conceived.
    assert [(c.eligible, c.bred, c.pregnant) for c in cycles] == [(1, 0, 0), (1, 1, 1)]
