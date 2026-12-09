from __future__ import annotations

import io
from datetime import UTC, date, datetime
from decimal import Decimal

from openpyxl import load_workbook

from src.application.services.today import TodayItem, TodaySection
from src.infrastructure.export.xlsx import (
    XLSX_MEDIA_TYPE,
    Column,
    Sheet,
    build_workbook,
    xlsx_response,
)
from src.interfaces.http.exports import (
    financial_report_sheets,
    margin_report_sheets,
    today_sheet,
)


def _load(content: bytes):
    return load_workbook(io.BytesIO(content))


def test_real_dates_numbers_and_spanish_booleans():
    rows = [
        {
            "d": date(2026, 10, 5),
            "dt": datetime(2026, 10, 5, 3, 0, tzinfo=UTC),  # 22:00 of the 4th in Ecuador
            "n": Decimal("12.50"),
            "s": "10.25",
            "b": True,
            "labels": ["a", "b"],
        },
        {"d": "2026-10-06", "dt": None, "n": None, "s": None, "b": False, "labels": []},
    ]
    sheet = Sheet(
        "Prueba: 1/2",
        [
            Column("Fecha", "d", "date"),
            Column("Día Ecuador", "dt", "date"),
            Column("Litros", "n", "number"),
            Column("Texto número", "s", "money"),
            Column("Sí/No", "b", "bool"),
            Column("Etiquetas", "labels"),
            Column("Calculado", lambda r: "x" if r["b"] else "y"),
        ],
        rows,
    )
    wb = _load(build_workbook([sheet]))
    ws = wb["Prueba- 1-2"]
    assert [c.value for c in ws[1]] == [
        "Fecha",
        "Día Ecuador",
        "Litros",
        "Texto número",
        "Sí/No",
        "Etiquetas",
        "Calculado",
    ]
    r2 = [c.value for c in ws[2]]
    assert r2[0] == datetime(2026, 10, 5) and ws["A2"].number_format == "dd/mm/yyyy"
    assert r2[1] == datetime(2026, 10, 4)
    assert r2[2] == 12.5 and isinstance(r2[2], float)
    assert r2[3] == 10.25
    assert r2[4:] == ["Sí", "a, b", "x"]
    assert ws["A3"].value == datetime(2026, 10, 6)
    assert ws["E3"].value == "No"
    assert ws.freeze_panes == "A2"


def test_response_headers():
    resp = xlsx_response("márgen 2026", [Sheet("A", [Column("X", "x")], [{"x": 1}])])
    assert resp.media_type == XLSX_MEDIA_TYPE
    cd = resp.headers["content-disposition"]
    assert cd.startswith('attachment; filename="mrgen 2026.xlsx"')
    assert "filename*=UTF-8''m%C3%A1rgen%202026.xlsx" in cd


def test_today_financial_and_margin_sheets():
    sections = [
        TodaySection(
            "dry_off", [TodayItem("Secar", "critical", tag="1", due_date=date(2026, 1, 2))]
        )
    ]
    ws = _load(build_workbook([today_sheet(sections)]))["Hoy"]
    assert [c.value for c in ws[2]][:6] == [
        "Por secar",
        "Urgente",
        "1",
        None,
        "Secar",
        datetime(2026, 1, 2),
    ]

    data = {
        "summary": {
            "total_revenue": 10.0,
            "period_from": "2026-10-01",
            "revenue_source": "deliveries",
        },
        "period_revenue": {"02/10": 4.0, "01/10": 6.0},
        "buyer_breakdown": [{"buyer_name": "P", "total_revenue": 10.0, "percentage": 100.0}],
    }
    wb = _load(
        build_workbook(financial_report_sheets(data, "daily", date(2026, 10, 1), date(2026, 10, 2)))
    )
    assert [[c.value for c in r] for r in wb["Por período"].iter_rows(min_row=2)] == [
        [datetime(2026, 10, 1), 6.0],
        [datetime(2026, 10, 2), 4.0],
    ]
    assert wb["Resumen"]["B2"].value == 10.0  # a number, not text
    assert wb["Resumen"]["B3"].value == datetime(2026, 10, 1)
    assert wb["Resumen"]["B4"].value == "Entregas"

    line = {
        "label": "Octubre 2026",
        "income_source": "deliveries",
        "liters": 100.0,
        "income": 50.0,
        "quality_adjustment": 0.0,
        "feed_cost": 20.0,
        "costs_by_category": {"VETERINARIO": 5.0, "MANO_DE_OBRA": 0.0, "OTRO": 0.0},
        "total_costs": 25.0,
        "iofc": 30.0,
        "margin": 25.0,
        "iofc_per_liter": 0.3,
        "milking_cow_days": 10,
        "iofc_per_cow_day": 3.0,
    }
    lot = {**line, "label": "Paridas"}
    data = {"months": [{**line, "lots": [lot]}], "totals": {**line, "label": "Total"}}
    wb = _load(build_workbook(margin_report_sheets(data)))
    rows = list(wb["Margen mensual"].iter_rows(min_row=2, values_only=True))
    assert [r[0] for r in rows] == ["Octubre 2026", "Total"]
    assert rows[0][11] == 30.0  # IOFC (after the Potreraje column)
    assert list(wb["Por lote"].iter_rows(min_row=2, values_only=True))[0][:2] == (
        "Octubre 2026",
        "Paridas",
    )
