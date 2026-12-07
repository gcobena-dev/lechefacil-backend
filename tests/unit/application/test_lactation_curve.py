from __future__ import annotations

import math
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.application.services.lactation_curve import (
    CowRecent,
    DayPoint,
    daily_points,
    fit_wood,
    low_producer_reason,
    project_305,
    rank_low_producers,
    recent_average,
)

CALVING = date(2026, 1, 1)


def wood(t, a=15.0, b=0.2, c=0.004):
    return a * t**b * math.exp(-c * t)


def pts(dims, f=wood):
    return [DayPoint(CALVING + timedelta(days=t), t, round(f(t), 2)) for t in dims]


def test_daily_points_sum_shifts_and_flag_withdrawal_days():
    p = [
        SimpleNamespace(date=CALVING + timedelta(days=1), volume_l=Decimal("4.5")),
        SimpleNamespace(date=CALVING + timedelta(days=1), volume_l=Decimal("3.5")),
        SimpleNamespace(date=CALVING + timedelta(days=2), volume_l=Decimal("7")),
        SimpleNamespace(date=CALVING - timedelta(days=1), volume_l=Decimal("9")),  # before calving
    ]
    out = daily_points(p, CALVING, {CALVING + timedelta(days=2)})
    assert [(x.dim, x.liters, x.discarded, x.sellable) for x in out] == [
        (1, 8.0, 0.0, 8.0),
        (2, 7.0, 7.0, 0.0),
    ]


def test_wood_fit_recovers_the_parameters():
    fit = fit_wood([(t, wood(t)) for t in range(1, 120)])
    assert fit.a == pytest.approx(15.0, rel=1e-6)
    assert fit.b == pytest.approx(0.2, rel=1e-6)
    assert fit.c == pytest.approx(0.004, rel=1e-6)
    assert fit.r2 == pytest.approx(1.0)
    assert fit.peak_dim == 50


def test_projection_with_wood_uses_records_and_fills_the_rest():
    points = pts(range(5, 121))  # 116 recorded days, DIM 5..120
    proj = project_305(points, current_dim=120)
    expected = sum(round(wood(t), 2) if 5 <= t <= 120 else wood(t) for t in range(1, 306))
    assert proj.method == "wood" and proj.confidence == "high"
    assert proj.liters_305 == pytest.approx(expected, abs=0.5)


def test_projection_falls_back_to_extension_with_little_data():
    points = [DayPoint(CALVING + timedelta(days=t), t, 10.0) for t in (10, 12, 14, 16)]
    proj = project_305(points, current_dim=16)
    # DIM 1..16 at 10 L (start padded, gaps interpolated), then 10 L * 0.9975^(t-16)
    tail = sum(10 * 0.9975 ** (t - 16) for t in range(17, 306))
    assert proj.method == "extension" and proj.confidence == "low"
    assert proj.liters_305 == pytest.approx(160 + tail, abs=0.1)


def test_projection_actual_when_closed_or_past_305():
    points = pts(range(1, 200))
    closed = project_305(points, current_dim=199, closed=True)
    assert closed.method == "actual"
    assert closed.liters_305 == pytest.approx(sum(p.liters for p in points), abs=0.1)
    long = project_305(pts(range(1, 330)), current_dim=329)
    assert long.method == "actual"
    assert long.liters_305 == pytest.approx(sum(round(wood(t), 2) for t in range(1, 306)), abs=0.1)
    assert project_305([], 10).method == "none"


def test_recent_average_uses_last_14_days_with_records():
    on = CALVING + timedelta(days=40)
    points = [DayPoint(CALVING + timedelta(days=t), t, float(t)) for t in (20, 27, 30, 40)]
    avg, n = recent_average(points, on)
    assert (avg, n) == (pytest.approx((27 + 30 + 40) / 3), 3)


def test_low_producers_compare_with_cows_at_similar_dim():
    cows = [
        CowRecent(uuid4(), 100, 10.0, 10),
        CowRecent(uuid4(), 110, 12.0, 10),
        CowRecent(uuid4(), 120, 14.0, 10),
        CowRecent(uuid4(), 105, 6.0, 10, projected_305=2100),  # the low one
        CowRecent(uuid4(), 300, 2.0, 10),  # late lactation: compared with the herd
        CowRecent(uuid4(), 50, 1.0, 2),  # not enough recent days
    ]
    ranked = rank_low_producers(cows)
    assert len(ranked) == 5
    low = next(r for r in ranked if r.cow.recent_avg == 6.0)
    assert low.peer_scope == "similar_dim" and low.peers == 3
    assert low.peer_avg == pytest.approx(12.0)
    assert low.change_pct == -50
    assert ranked[0].cow.recent_avg == 2.0 and ranked[0].peer_scope == "herd"
    assert low_producer_reason(low) == (
        "Promedio 14 días 6,0 L/día vs 12,0 L/día de vacas con DEL similar (-50 %), DEL 105;"
        " proyección 305 días 2.100 L"
    )
