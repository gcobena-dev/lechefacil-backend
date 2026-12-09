from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from src.application.services.progeny import LactationSpan
from src.application.services.progeny_metrics import (
    Facts,
    Service,
    conception,
    daughters_metrics,
    days_open,
    service_from_row,
    service_metrics,
    still_in_herd,
)

TODAY = date(2026, 12, 1)


def svc(cow, status, day, sire=None):
    return Service(cow, sire, day, status)


def facts(spans=(), services=(), birth=None, gone=None):
    return Facts(TODAY, birth or {}, list(spans), list(services), gone or {})


def test_service_row_takes_the_date_of_a_datetime():
    s = service_from_row((uuid4(), None, datetime(2026, 3, 5, 14, tzinfo=UTC), "OPEN"))
    assert s.day == date(2026, 3, 5)


def test_heifer_and_cow_conception_are_kept_apart():
    cow = uuid4()
    calved = date(2025, 6, 1)
    f = facts(
        spans=[LactationSpan(cow, 1, calved, None)],
        services=[
            svc(cow, "OPEN", date(2024, 8, 1)),  # as a heifer
            svc(cow, "CONFIRMED", date(2024, 8, 22)),
            svc(cow, "OPEN", date(2025, 8, 1)),  # as a cow
            svc(cow, "OPEN", date(2025, 8, 22)),
            svc(cow, "LOST", date(2025, 9, 12)),  # conceived, then lost
            svc(cow, "PENDING", date(2025, 10, 3)),  # no result: ignored
        ],
    )
    assert conception(f, {cow}, as_cows=False) == (0.5, 1)
    assert conception(f, {cow}, as_cows=True) == (pytest.approx(1 / 3), 1)


def test_a_cow_first_recorded_in_a_later_lactation_was_never_a_heifer_here():
    cow = uuid4()
    f = facts(
        spans=[LactationSpan(cow, 3, date(2025, 6, 1), None)],
        services=[svc(cow, "CONFIRMED", date(2025, 1, 1))],
    )
    assert conception(f, {cow}, as_cows=False) == (None, 0)
    assert conception(f, {cow}, as_cows=True) == (1.0, 1)


def test_days_open_from_each_calving_to_the_service_she_conceived_from():
    cow = uuid4()
    c1, c2 = date(2024, 1, 1), date(2025, 1, 10)
    f = facts(
        spans=[LactationSpan(cow, 1, c1, c2), LactationSpan(cow, 2, c2, None)],
        services=[
            svc(cow, "OPEN", c1 + timedelta(days=60)),
            svc(cow, "CONFIRMED", c1 + timedelta(days=90)),
            svc(cow, "CONFIRMED", c2 + timedelta(days=110)),
        ],
    )
    assert days_open(f, {cow}) == (100, 1)


def test_still_in_herd_counts_adults_only_and_says_how_the_rest_left():
    stay, sold, culled, calf = uuid4(), uuid4(), uuid4(), uuid4()
    old = TODAY - timedelta(days=1000)
    f = facts(
        birth={stay: old, sold: old, culled: old, calf: TODAY - timedelta(days=100)},
        gone={sold: "SOLD", culled: "CULLED", calf: "SOLD"},
    )
    v, n, left = still_in_herd(f, {stay, sold, culled, calf})
    assert (v, n) == (pytest.approx(1 / 3), 3)
    assert left == {"sold": 1, "culled": 1, "dead": 0}


def test_daughters_metrics_leave_out_what_has_no_data():
    d, h = uuid4(), uuid4()
    f = facts(services=[svc(d, "CONFIRMED", date(2025, 1, 1)), svc(h, "OPEN", date(2025, 1, 1))])
    m = {x.key: x for x in daughters_metrics(f, {d}, {h})}
    assert set(m) == {"heifer_conception"}
    assert (m["heifer_conception"].value, m["heifer_conception"].herd_value) == (1.0, 0.0)
    assert m["heifer_conception"].low_confidence is True


def test_a_bulls_services_and_how_his_pregnancies_ended():
    bull, other = uuid4(), uuid4()
    calved, lost, ongoing, unknown, rest = (uuid4() for _ in range(5))
    served = TODAY - timedelta(days=400)
    f = facts(
        spans=[
            LactationSpan(calved, 2, served + timedelta(days=283), None),
            LactationSpan(rest, 2, served + timedelta(days=280), None),
        ],
        services=[
            svc(calved, "OPEN", served - timedelta(days=21), bull),
            svc(calved, "CONFIRMED", served, bull),
            svc(lost, "LOST", served, bull),
            svc(ongoing, "CONFIRMED", TODAY - timedelta(days=100), bull),
            svc(unknown, "CONFIRMED", served, bull),  # no calving recorded after it
            svc(ongoing, "PENDING", TODAY - timedelta(days=5), bull),
            svc(rest, "CONFIRMED", served, other),
            svc(rest, "OPEN", served - timedelta(days=21), other),
        ],
    )
    m = {x.key: x for x in service_metrics(f, {bull})}
    semen = m["semen_conception"]
    assert semen.value == pytest.approx(4 / 5)  # 4 conceived of 5 with a result
    assert semen.detail == {"services": 6, "conceived": 4, "pending": 1}
    assert semen.herd_value == 0.5
    loss = m["pregnancy_loss"]
    assert loss.detail == {"total": 4, "calved": 1, "lost": 1, "ongoing": 1, "unknown": 1}
    assert loss.value == pytest.approx(1 / 3)
    assert service_metrics(f, {uuid4()}) == []
