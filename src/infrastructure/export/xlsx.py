"""One shared Excel (.xlsx) writer for every export.

Each sheet is a list of columns (Spanish header + how to read the value of a
row) and rows (dicts or objects). Dates are written as real Excel dates
(dd/mm/yyyy), numbers as numbers (Decimal -> float), booleans as Sí/No.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote
from uuid import UUID

from fastapi import Response

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

FORMATS = {
    "date": "dd/mm/yyyy",
    "datetime": "dd/mm/yyyy hh:mm",
    "int": "0",
    "number": "#,##0.00",
    "money": "#,##0.00",
    "pct": "0.0",
    "decimal4": "0.0000",
}


@dataclass(slots=True)
class Column:
    header: str
    value: str | Callable[[Any], Any]  # key / attribute name, or a function of the row
    kind: str = "text"  # text | date | datetime | int | number | money | pct | decimal4 | bool
    width: int | None = None


@dataclass(slots=True)
class Sheet:
    title: str
    columns: list[Column]
    rows: Iterable[Any] = field(default_factory=list)


def _get(row: Any, col: Column) -> Any:
    if callable(col.value):
        return col.value(row)
    if isinstance(row, dict):
        return row.get(col.value)
    return getattr(row, col.value, None)


def cell_value(value: Any, kind: str) -> Any:
    """Normalize a value for openpyxl (real dates and numbers)."""
    if value is None:
        return None
    if kind == "bool":
        return "Sí" if value else "No"
    if kind in ("date", "datetime"):
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value) if "T" in value else date.fromisoformat(value)
            except ValueError:
                return value
        if isinstance(value, datetime):
            if value.tzinfo is not None:
                from src.utils.datetime_tz import DEFAULT_TZ

                value = value.astimezone(DEFAULT_TZ).replace(tzinfo=None)
            return value if kind == "datetime" else value.date()
        return value
    if kind in FORMATS and kind not in ("date", "datetime"):
        if isinstance(value, Decimal):
            return int(value) if kind == "int" else float(value)
        if isinstance(value, str):
            try:
                return float(value)
            except ValueError:
                return value
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (list, tuple, set)):
        return ", ".join(str(v) for v in value)
    if isinstance(value, UUID):
        return str(value)
    return value


def _safe_title(title: str, used: set[str]) -> str:
    clean = "".join("-" if ch in "[]:*?/\\" else ch for ch in title)[:31] or "Hoja"
    base, n = clean, 2
    while clean in used:
        suffix = f" ({n})"
        clean = base[: 31 - len(suffix)] + suffix
        n += 1
    used.add(clean)
    return clean


def build_workbook(sheets: list[Sheet]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    used: set[str] = set()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="2E7D32")
    for sheet in sheets:
        ws = wb.create_sheet(_safe_title(sheet.title, used))
        ws.append([c.header for c in sheet.columns])
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
        widths = [len(c.header) for c in sheet.columns]
        for r, row in enumerate(sheet.rows, start=2):
            for i, col in enumerate(sheet.columns):
                v = cell_value(_get(row, col), col.kind)
                cell = ws.cell(row=r, column=i + 1, value=v)
                if col.kind in FORMATS and v is not None and not isinstance(v, str):
                    cell.number_format = FORMATS[col.kind]
                widths[i] = max(widths[i], 10 if col.kind == "date" else len(str(v or "")))
        for i, col in enumerate(sheet.columns):
            ws.column_dimensions[get_column_letter(i + 1)].width = col.width or min(
                max(widths[i] + 2, 8), 60
            )
        ws.freeze_panes = "A2"
        if ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def xlsx_response(filename: str, sheets: list[Sheet]) -> Response:
    if not filename.endswith(".xlsx"):
        filename += ".xlsx"
    ascii_name = filename.encode("ascii", "ignore").decode() or "export.xlsx"
    return Response(
        content=build_workbook(sheets),
        media_type=XLSX_MEDIA_TYPE,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
            ),
        },
    )
