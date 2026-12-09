from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from src.infrastructure.reports.report_service import ReportService
from src.interfaces.http.exports import animals_report_sheets


def _p(animal_id, day, liters):
    return SimpleNamespace(animal_id=animal_id, date=day, volume_l=Decimal(liters))


def test_cow_day_stats_sums_shifts_and_skips_empty_records():
    a, b = uuid4(), uuid4()
    d1, d2 = date(2026, 12, 1), date(2026, 12, 2)
    productions = [
        _p(a, d1, "4"),
        _p(a, d1, "2"),  # second milking of the same day: still one cow-day
        _p(b, d1, "5"),
        _p(a, d2, "7"),
        _p(b, d2, "0"),  # nothing milked: not a cow-day
        _p(None, d2, "3"),  # bulk record without a cow
    ]
    cow_days, avg_cows, per_cow_day = ReportService._cow_day_stats(productions)
    assert cow_days == 3
    assert avg_cows == Decimal("1.5")
    assert per_cow_day == Decimal("6")


def test_cow_day_stats_empty():
    assert ReportService._cow_day_stats([]) == (0, Decimal("0"), Decimal("0"))


def test_animals_report_sheets_has_per_day_columns():
    data = {
        "summary": {"total_animals": 3, "active_animals": 2, "inactive_animals": 1},
        "animals": [
            {
                "tag": "001",
                "name": "A",
                "status": "En lactancia",
                "total_liters": 70.0,
                "milking_days": 10,
                "avg_per_day": 7.0,
            },
        ],
    }
    summary, per_animal = animals_report_sheets(data)
    assert [c.header for c in per_animal.columns][-2:] == ["Días de ordeño", "Litros por día"]
    assert any(r["k"] == "En el hato" for r in summary.rows)
