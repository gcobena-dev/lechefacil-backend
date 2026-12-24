"""Excel sheets of each exportable screen and report (Spanish headers).

All of them go through infrastructure.export.xlsx (one writer).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from src.infrastructure.export.xlsx import Column, Sheet

SEVERITY_ES = {"info": "Info", "warning": "Atención", "critical": "Urgente"}
SHIFT_ES = {"AM": "Mañana", "PM": "Tarde"}
EVENT_TYPE_ES = {
    "VACCINATION": "Vacunación",
    "TREATMENT": "Tratamiento",
    "VET_OBSERVATION": "Observación veterinaria",
    "EMERGENCY": "Emergencia",
}
COST_CATEGORY_ES = {
    "ALIMENTO": "Alimento",
    "VETERINARIO": "Veterinario",
    "MANO_DE_OBRA": "Mano de obra",
    "OTRO": "Otro",
    "POTRERAJE": "Potreraje",
}
INCOME_SOURCE_ES = {
    "deliveries": "Entregas",
    "production_estimate": "Estimado de producción",
    "mixed": "Mixto",
}
SUMMARY_LABELS = {
    "total_liters_produced": "Total litros producidos",
    "discarded_withdrawal_liters": "Litros descartados por retiro",
    "sellable_liters": "Litros vendibles",
    "total_liters_delivered": "Total litros entregados",
    "retention_difference": "Diferencia (producido − entregado)",
    "retention_percentage": "Porcentaje entregado",
    "total_records": "Registros",
    "avg_per_record": "Promedio por registro (L)",
    "period_from": "Desde",
    "period_to": "Hasta",
    "period_days": "Días del período",
    "total_revenue": "Ingresos totales",
    "revenue_source": "Fuente de ingresos",
    "production_revenue": "Valor de la producción vendible",
    "estimated_production_value": "Valor estimado de la producción",
    "delivery_revenue": "Ingresos por entregas",
    "quality_adjustment": "Ajuste por calidad",
    "delivery_revenue_with_quality": "Ingresos por entregas con calidad",
    "avg_price_per_liter": "Precio promedio por litro",
    "cow_days": "Vacas-día ordeñadas",
    "avg_milking_cows": "Vacas en ordeño (promedio)",
    "avg_per_cow_day": "Litros por vaca al día",
    "total_animals": "Animales",
    "active_animals": "En el hato",
    "inactive_animals": "Vendidos, muertos o descartados",
    "milking_animals": "Vacas con ordeño en el período",
}


def _label(animal) -> str:
    return " ".join(x for x in (animal.get("tag"), animal.get("name")) if x) if animal else ""


# --- Lists -------------------------------------------------------------------


def today_sheet(sections) -> Sheet:
    rows = [{"section": s, "item": i} for s in sections for i in s.items]
    return Sheet(
        "Hoy",
        [
            Column("Sección", lambda r: r["section"].title),
            Column("Severidad", lambda r: SEVERITY_ES.get(r["item"].severity)),
            Column("Arete", lambda r: r["item"].tag),
            Column("Nombre", lambda r: r["item"].name),
            Column("Detalle", lambda r: r["item"].detail),
            Column("Fecha", lambda r: r["item"].due_date, "date"),
            Column("Días", lambda r: r["item"].days, "int"),
            Column("Turno", lambda r: SHIFT_ES.get(r["item"].shift or "")),
        ],
        rows,
    )


def animals_sheet(items) -> Sheet:
    return Sheet(
        "Animales",
        [
            Column("Arete", "tag"),
            Column("Nombre", "name"),
            Column("Sexo", lambda a: {"FEMALE": "Hembra", "MALE": "Macho"}.get(a.sex or "")),
            Column("Raza", "breed"),
            Column("Lote", "lot"),
            Column("Estado", "status"),
            Column("Estado reproductivo", "repro_status"),
            Column("Días en leche", "days_in_milk", "int"),
            Column("Lactancia N°", "lactation_number", "int"),
            Column("Fecha de nacimiento", "birth_date", "date"),
            Column("En retiro de leche", "in_milk_withdrawal", "bool"),
            Column("Retiro hasta", "withdrawal_until", "date"),
            Column("Etiquetas", "labels"),
        ],
        items,
    )


def productions_sheet(items, animals: dict, include_money: bool = False) -> Sheet:
    def animal(p):
        a = animals.get(p.animal_id)
        return a

    return Sheet(
        "Producción",
        [
            Column("Fecha", lambda p: p.date, "date"),
            Column("Turno", lambda p: SHIFT_ES.get(p.shift, p.shift)),
            Column("Arete", lambda p: animal(p).tag if animal(p) else None),
            Column("Nombre", lambda p: animal(p).name if animal(p) else None),
            Column("Cantidad ingresada", "input_quantity", "number"),
            Column("Unidad", "input_unit"),
            Column("Litros", "volume_l", "number"),
            *(
                [
                    Column("Precio por litro", "price_snapshot", "decimal4"),
                    Column("Valor", "amount", "money"),
                ]
                if include_money
                else []
            ),
            Column("En retiro (descartar)", "in_withdrawal", "bool"),
            Column("Notas", "notes"),
        ],
        items,
    )


def health_records_sheet(items) -> Sheet:
    return Sheet(
        "Salud",
        [
            Column("Fecha", lambda r: r.occurred_at, "date"),
            Column("Arete", lambda r: r.animal.tag if r.animal else None),
            Column("Nombre", lambda r: r.animal.name if r.animal else None),
            Column("Tipo", lambda r: EVENT_TYPE_ES.get(r.event_type, r.event_type)),
            Column("Producto", lambda r: r.medication or r.vaccine_name),
            Column("Veterinario", "veterinarian"),
            Column("Costo", "cost", "money"),
            Column("Días de tratamiento", "duration_days", "int"),
            Column("Días de retiro", "withdrawal_days", "int"),
            Column("Retiro hasta", "withdrawal_until", "date"),
            Column("En retiro hoy", "in_withdrawal", "bool"),
            Column("Próxima dosis", "next_dose_date", "date"),
            Column("Notas", "notes"),
        ],
        items,
    )


# --- Reports -----------------------------------------------------------------


def _summary_sheet(summary: dict[str, Any], title: str = "Resumen") -> Sheet:
    rows = []
    for k, v in summary.items():
        if k == "revenue_source":
            v = INCOME_SOURCE_ES.get(v, v)
        kind = "date" if k in ("period_from", "period_to") else "text"
        rows.append({"k": SUMMARY_LABELS.get(k, k), "v": v, "kind": kind})
    return Sheet(
        title,
        [
            Column("Indicador", "k"),
            Column("Valor", lambda r: _as_cell(r["v"], r["kind"])),
        ],
        rows,
    )


def _as_cell(v, kind):
    if kind == "date" and isinstance(v, str):
        return date.fromisoformat(v)
    return v


def _period_key_to_date(key: str, date_from: date, date_to: date):
    """'27/10' of a daily report -> the date of the range with that day/month."""
    d = date_from
    while d <= date_to:
        if d.strftime("%d/%m") == key:
            return d
        d += timedelta(days=1)
    return key


def _period_rows(series: dict[str, dict], period: str, date_from: date, date_to: date) -> list:
    keys: list[str] = []
    for values in series.values():
        for k in values:
            if k not in keys:
                keys.append(k)
    rows = []
    for k in keys:
        when = _period_key_to_date(k, date_from, date_to) if period == "daily" else k
        rows.append({"period": when, **{name: values.get(k) for name, values in series.items()}})
    if period == "daily":
        rows.sort(key=lambda r: str(r["period"]))
    return rows


def production_report_sheets(data: dict, period: str, date_from: date, date_to: date):
    sheets = [_summary_sheet(data.get("summary", {}))]
    kind = "date" if period == "daily" else "text"
    sheets.append(
        Sheet(
            "Por período",
            [
                Column("Período", "period", kind),
                Column("Litros producidos", "produced", "number"),
                Column("Litros entregados", "delivered", "number"),
            ],
            _period_rows(
                {
                    "produced": data.get("period_production_data", {}),
                    "delivered": data.get("period_delivery_data", {}),
                },
                period,
                date_from,
                date_to,
            ),
        )
    )
    animals = {a["id"]: a for a in data.get("animals", [])}
    daily = []
    for key, per_animal in (data.get("daily_by_animal") or {}).items():
        when = _period_key_to_date(key, date_from, date_to)
        for aid, v in per_animal.items():
            a = animals.get(aid, {})
            daily.append(
                {
                    "date": when,
                    "tag": a.get("tag"),
                    "name": a.get("name"),
                    "weight_lb": v.get("weight_lb"),
                    "liters": v.get("total_liters"),
                }
            )
    daily.sort(key=lambda r: (str(r["date"]), r["tag"] or ""))
    sheets.append(
        Sheet(
            "Diario por animal",
            [
                Column("Fecha", "date", "date"),
                Column("Arete", "tag"),
                Column("Nombre", "name"),
                Column("Peso (lb)", "weight_lb", "number"),
                Column("Litros", "liters", "number"),
            ],
            daily,
        )
    )
    return sheets


def financial_report_sheets(data: dict, period: str, date_from: date, date_to: date):
    kind = "date" if period == "daily" else "text"
    return [
        _summary_sheet(data.get("summary", {})),
        Sheet(
            "Por período",
            [Column("Período", "period", kind), Column("Ingresos", "revenue", "money")],
            _period_rows({"revenue": data.get("period_revenue", {})}, period, date_from, date_to),
        ),
        Sheet(
            "Por comprador",
            [
                Column("Comprador", "buyer_name"),
                Column("Ingresos", "total_revenue", "money"),
                Column("Porcentaje", "percentage", "pct"),
            ],
            data.get("buyer_breakdown", []),
        ),
    ]


def animals_report_sheets(data: dict):
    return [
        _summary_sheet(data.get("summary", {})),
        Sheet(
            "Por animal",
            [
                Column("Arete", "tag"),
                Column("Nombre", "name"),
                Column("Estado", "status"),
                Column("Litros", "total_liters", "number"),
                Column("Días de ordeño", "milking_days", "int"),
                Column("Litros por día", "avg_per_day", "number"),
            ],
            data.get("animals", []),
        ),
    ]


def health_report_sheets(data: dict):
    return [
        Sheet(
            "Resumen",
            [
                Column("Tipo", "label"),
                Column("Eventos", "count", "int"),
                Column("Costo", "cost", "money"),
            ],
            [
                *data.get("by_type", []),
                {
                    "label": "Total",
                    "count": data.get("total_events"),
                    "cost": data.get("total_cost"),
                },
            ],
        ),
        Sheet(
            "Eventos",
            [
                Column("Fecha", "date", "date"),
                Column("Animal", "animal"),
                Column("Tipo", "type_label"),
                Column("Producto", "product"),
                Column("Veterinario", "veterinarian"),
                Column("Costo", "cost", "money"),
                Column("Retiro hasta", "withdrawal_until", "date"),
                Column("Notas", "notes"),
            ],
            data.get("events", []),
        ),
        Sheet(
            "Retiros activos",
            [
                Column("Animal", "animal"),
                Column("Hasta", "until", "date"),
                Column("Producto", "product"),
            ],
            data.get("active_withdrawals", []),
        ),
        Sheet(
            "Ubre",
            [
                Column("Animal", "animal"),
                Column("Clasificación", "classification"),
                Column("Última prueba", "last_test_on", "date"),
                Column("Cuartos positivos", "positive_quarters"),
            ],
            data.get("udder_alerts", []),
        ),
        Sheet(
            "Protocolos por aplicar",
            [
                Column("Protocolo", "protocol"),
                Column("Animal", "animal"),
                Column("Vence", "due_date", "date"),
                Column("Estado", "status"),
                Column("Primera vez", "first_time", "bool"),
            ],
            data.get("protocols_due", []),
        ),
    ]


def _margin_columns(first: Column) -> list[Column]:
    return [
        first,
        Column("Fuente de ingresos", lambda r: INCOME_SOURCE_ES.get(r["income_source"])),
        Column("Litros", "liters", "number"),
        Column("Ingreso por leche", "income", "money"),
        Column("Ajuste por calidad", "quality_adjustment", "money"),
        Column("Alimento", "feed_cost", "money"),
        *[
            Column(COST_CATEGORY_ES[c], lambda r, c=c: r["costs_by_category"].get(c), "money")
            for c in ("VETERINARIO", "MANO_DE_OBRA", "POTRERAJE", "OTRO")
        ],
        Column("Costos totales", "total_costs", "money"),
        Column("Ingreso sobre alimento (IOFC)", "iofc", "money"),
        Column("Venta de animales (neto)", "livestock_sales", "money"),
        Column("Compra de animales", "livestock_purchases", "money"),
        Column("Margen", "margin", "money"),
        Column("IOFC por litro", "iofc_per_liter", "decimal4"),
        Column("Vacas-día en ordeño", "milking_cow_days", "int"),
        Column("IOFC por vaca por día", "iofc_per_cow_day", "decimal4"),
    ]


def margin_report_sheets(data: dict):
    months = [*data.get("months", []), data.get("totals", {})]
    lots = [
        {**lot, "month": m["label"]} for m in data.get("months", []) for lot in m.get("lots", [])
    ]
    return [
        Sheet("Margen mensual", _margin_columns(Column("Mes", "label")), months),
        Sheet(
            "Por lote",
            [Column("Mes", "month"), *_margin_columns(Column("Lote", "label"))],
            lots,
        ),
    ]


TRADE_KIND_ES = {"SALE": "Venta", "PURCHASE": "Compra"}
TRADE_PRICING_ES = {"PER_KG": "Por kg", "PER_HEAD": "Por cabeza", "TOTAL": "Total"}
TRADE_CHANNEL_ES = {
    "FERIA": "Feria",
    "MATADERO": "Matadero",
    "INTERMEDIARIO": "Intermediario",
    "FINCA": "Finca",
    "OTRO": "Otro",
}


def livestock_trades_sheets(trades: list[dict], animals: list[dict], legacy: list[dict]):
    """Compras y ventas de animales: one row per trade, one per animal, and the
    sales recorded one by one."""
    return [
        Sheet(
            "Compras y ventas",
            [
                Column("Fecha", "date", "date"),
                Column("Tipo", lambda r: TRADE_KIND_ES.get(r["kind"])),
                Column("Contacto", "contact_name"),
                Column("Destino / origen", lambda r: TRADE_CHANNEL_ES.get(r["channel"] or "")),
                Column("Forma de precio", lambda r: TRADE_PRICING_ES.get(r["pricing"])),
                Column("Cabezas", "heads", "int"),
                Column("Kg", "kg", "number"),
                Column("Bruto", "gross", "money"),
                Column("Gastos", "expenses", "money"),
                Column("Neto (venta) / costo (compra)", "net", "money"),
                Column("$/kg promedio", "avg_price_per_kg", "decimal4"),
                Column("$/cabeza promedio", "avg_price_per_head", "money"),
                Column("Sin peso", "missing_weight", "int"),
                Column("Guía", "guide_number"),
                Column("Aretes", lambda r: ", ".join(r.get("tags") or [])),
                Column("Notas", "notes"),
            ],
            trades,
        ),
        Sheet(
            "Por animal",
            [
                Column("Fecha", "date", "date"),
                Column("Tipo", lambda r: TRADE_KIND_ES.get(r["kind"])),
                Column("Arete", "tag"),
                Column("Nombre", "name"),
                Column("Kg", "weight_kg", "number"),
                Column("Bruto", "gross", "money"),
                Column("Gastos", "expenses", "money"),
                Column("Neto / costo", "net", "money"),
                Column("Contacto", "contact_name"),
            ],
            animals,
        ),
        Sheet(
            "Ventas sueltas",
            [
                Column("Fecha", "date", "date"),
                Column("Arete", "tag"),
                Column("Nombre", "name"),
                Column("Precio", "price", "money"),
                Column("Comprador (texto)", "buyer"),
            ],
            legacy,
        ),
    ]


CATEGORY_ES = {
    "TERNERO": "Ternero",
    "TERNERA": "Ternera",
    "TORETE": "Torete",
    "NOVILLO": "Novillo",
    "TORO": "Toro",
    "VACONA": "Vacona",
    "VACA": "Vaca",
    None: "Sin categoría",
}


def herd_report_sheets(report: dict):
    """Hato: stock by category, monthly movements and the totals."""
    return [
        Sheet(
            "Existencias",
            [
                Column("Categoría", lambda r: CATEGORY_ES.get(r["category"], r["category"])),
                Column("Cabezas", "heads", "int"),
                Column("Pesados", "weighed", "int"),
                Column("Peso promedio (kg)", "avg_kg", "number"),
            ],
            report["by_category"],
        ),
        Sheet(
            "Movimientos",
            [
                Column("Mes", "month"),
                Column("Nacimientos", "births", "int"),
                Column("Compras", "purchases", "int"),
                Column("Ventas", "sales", "int"),
                Column("Muertes", "deaths", "int"),
                Column("Descartes", "culls", "int"),
                Column("Cambios de categoría", "category_changes", "int"),
                Column("Existencias al cierre", "stock_end", "int"),
            ],
            [*report["months"], report["totals"]],
        ),
    ]


def beef_report_sheets(report: dict):
    """Carne: herd value by category, results per animal sold and per lot."""
    val = report["valuation"]
    prof = report["profitability"]
    return [
        Sheet(
            "Valor del hato",
            [
                Column("Categoría", lambda r: CATEGORY_ES.get(r["category"], r["category"])),
                Column("Cabezas", "heads", "int"),
                Column("Pesados", "weighed", "int"),
                Column("Kg", "kg", "number"),
                Column("Con peso proyectado", "projected", "int"),
                Column("$/kg", "price_per_kg", "decimal4"),
                Column("$/cabeza", "price_per_head", "money"),
                Column(
                    "Precio de",
                    lambda r: {"price": "Referencia", "sales": "Ventas"}.get(r["source"] or "", ""),
                ),
                Column("Valor", "value", "money"),
                Column("Sin valorar", "unvalued", "int"),
            ],
            val["rows"],
        ),
        Sheet(
            "Por animal vendido",
            [
                Column("Arete", "tag"),
                Column("Nombre", "name"),
                Column("Lote", "lot"),
                Column("Fecha de venta", "sale_date", "date"),
                Column("Kg venta", "sale_kg", "number"),
                Column("Neto venta", "sale_net", "money"),
                Column("Fecha de compra", "purchase_date", "date"),
                Column("Kg compra", "purchase_kg", "number"),
                Column("Costo compra", "purchase_cost", "money"),
                Column("Potreraje", "grazing_cost", "money"),
                Column("Días", "days", "int"),
                Column("Kg ganados", "kg_gained", "number"),
                Column("Ganancia diaria (kg)", "adg_kg_day", "decimal4"),
                Column("Resultado", "result", "money"),
            ],
            prof["animals"],
        ),
        Sheet(
            "Por lote",
            [
                Column("Lote", lambda r: r["lot"] or "Sin lote"),
                Column("Cabezas", "heads", "int"),
                Column("Vendidos", "sold_heads", "int"),
                Column("Neto ventas", "sale_net", "money"),
                Column("Costo compras", "purchase_cost", "money"),
                Column("Costos del lote", "costs", "money"),
                Column("Kg producidos", "kg_produced", "number"),
                Column("Con peso", "weighed_heads", "int"),
                Column("Ganancia diaria (kg)", "adg_kg_day", "decimal4"),
                Column("Costo por kg", "cost_per_kg", "money"),
                Column("Ventas − compras − costos", "result", "money"),
                Column("En el lote al cierre", "heads_now", "int"),
                Column("Valor en pie al cierre", "value_now", "money"),
            ],
            prof["lots"],
        ),
        Sheet(
            "Ventas por mes",
            [
                Column("Mes", "month"),
                Column(
                    "Destino",
                    lambda r: TRADE_CHANNEL_ES.get(r["channel"] or "", "Sin destino"),
                ),
                Column("Cabezas", "heads", "int"),
                Column("Kg", "kg", "number"),
                Column("Neto", "net", "money"),
                Column("$/kg promedio", "avg_per_kg", "money"),
            ],
            prof["sales_by_month"],
        ),
    ]
