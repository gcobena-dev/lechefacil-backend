from __future__ import annotations

from decimal import Decimal

from src.interfaces.http.routers.dashboard import trend_vs_yesterday


def test_liters_trend_is_null_without_milk_yesterday():
    assert trend_vs_yesterday(Decimal("120"), Decimal("0"), none_if_no_base=True) is None
    assert trend_vs_yesterday(Decimal("0"), Decimal("0"), none_if_no_base=True) is None
    assert trend_vs_yesterday(Decimal("110"), Decimal("100"), none_if_no_base=True) == "+10.0%"
    assert trend_vs_yesterday(Decimal("90"), Decimal("100")) == "-10.0%"
    # Revenue and average keep their string-only contract.
    assert trend_vs_yesterday(Decimal("5"), Decimal("0")) == "+100%"
