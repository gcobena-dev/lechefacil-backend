from __future__ import annotations

from datetime import UTC, date, datetime

from src.interfaces.http.routers.dashboard import repro_period_bounds


def test_reproduction_kpis_use_ecuador_days():
    start, end = repro_period_bounds(date(2026, 12, 1), date(2026, 12, 6))
    # Ecuador is UTC-5: its days run from 05:00 UTC to 04:59:59.999999 UTC.
    assert start == datetime(2026, 12, 1, 5, tzinfo=UTC)
    assert end == datetime(2026, 12, 7, 4, 59, 59, 999999, tzinfo=UTC)
