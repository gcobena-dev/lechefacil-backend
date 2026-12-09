from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from src.application.interfaces.unit_of_work import UnitOfWork
from src.domain.models.animal_status import INACTIVE_STATUS_CODES
from src.domain.value_objects.owner_type import OwnerType
from src.infrastructure.reports.pdf_generator import PDFGenerator
from src.interfaces.http.schemas.reports import ReportRequest, ReportResponse


class ReportService:
    def __init__(self, pdf_generator: PDFGenerator):
        self.pdf_generator = pdf_generator

    @staticmethod
    def _round_floats(obj, ndigits: int = 2):
        """Recursively round float/Decimal values in dicts/lists to given decimals.
        Leaves non-numeric values untouched. Used to normalize JSON report data.
        """
        from decimal import Decimal as _D

        if isinstance(obj, dict):
            return {k: ReportService._round_floats(v, ndigits) for k, v in obj.items()}
        if isinstance(obj, list):
            return [ReportService._round_floats(v, ndigits) for v in obj]
        if isinstance(obj, float):
            return round(obj, ndigits)
        if isinstance(obj, _D):
            return round(float(obj), ndigits)
        return obj

    async def _get_filtered_animal_ids(
        self, tenant_id: UUID, request: ReportRequest, uow: UnitOfWork
    ) -> list[UUID] | None:
        """Get animal IDs based on filters (labels, breed, lot, status, or specific animal_ids)"""
        if not request.filters:
            return None

        # If specific animal_ids provided, use those
        if request.filters.animal_ids:
            return request.filters.animal_ids

        # If any other filters provided, get all animals and filter
        if (
            request.filters.labels
            or request.filters.breed_ids
            or request.filters.lot_ids
            or request.filters.status_ids
        ):
            animals = await uow.animals.list(tenant_id)
            filtered_animals = []

            for animal in animals:
                # Filter by labels
                if request.filters.labels:
                    if not animal.labels or not any(
                        label in animal.labels for label in request.filters.labels
                    ):
                        continue

                # Filter by breed_ids
                if request.filters.breed_ids:
                    if not animal.breed_id or animal.breed_id not in request.filters.breed_ids:
                        continue

                # Filter by lot_ids
                if request.filters.lot_ids:
                    if (
                        not animal.current_lot_id
                        or animal.current_lot_id not in request.filters.lot_ids
                    ):
                        continue

                # Filter by status_ids
                if request.filters.status_ids:
                    if not animal.status_id or animal.status_id not in request.filters.status_ids:
                        continue

                filtered_animals.append(animal.id)

            # An empty list means "no animal matches": the report must come out
            # empty, not fall back to the whole farm (None = no filter at all)
            return filtered_animals

        return None

    async def generate_production_report(
        self,
        tenant_id: UUID,
        request: ReportRequest,
        uow: UnitOfWork,
        storage_service=None,
        include_money: bool = True,
    ) -> ReportResponse:
        """Generate production report.

        include_money=False leaves out every money figure (roles that may not
        see the farm's income: workers and vets).
        """
        report_id = str(uuid.uuid4())

        # Get filtered animal IDs
        animal_ids = await self._get_filtered_animal_ids(tenant_id, request, uow)

        # Get production data - if specific animals requested, process multiple queries
        if animal_ids is not None:
            # One query for the range, then keep the chosen animals (was one query per animal)
            wanted = set(animal_ids)
            productions = [
                p
                for p in await uow.milk_productions.list(
                    tenant_id, date_from=request.date_from, date_to=request.date_to, animal_id=None
                )
                if p.animal_id in wanted
            ]
        else:
            # Get all productions
            productions = await uow.milk_productions.list(
                tenant_id, date_from=request.date_from, date_to=request.date_to, animal_id=None
            )

        # Get delivery data for the same period
        try:
            deliveries = await uow.milk_deliveries.list(
                tenant_id, date_from=request.date_from, date_to=request.date_to, buyer_id=None
            )
            # Apply buyer filters if present
            if request.filters and request.filters.buyer_ids:
                buyer_id_set = set(request.filters.buyer_ids)
                deliveries = [d for d in deliveries if getattr(d, "buyer_id", None) in buyer_id_set]
        except Exception:
            # If deliveries not available, use empty list
            deliveries = []

        # Calculate KPIs
        total_liters_produced = sum(p.volume_l for p in productions)
        # Milk of cows in withdrawal (live): discarded, not sellable.
        from src.application.services.milk_withdrawal import load_withdrawal_spans, milk_by_day

        spans = await load_withdrawal_spans(
            uow,
            tenant_id,
            request.date_from,
            request.date_to,
            {p.animal_id for p in productions if p.animal_id},
        )
        discarded_withdrawal = sum(
            (m.discarded for m in milk_by_day(productions, spans).values()), Decimal("0")
        )
        total_liters_delivered = sum(d.volume_l for d in deliveries)
        total_revenue = (
            sum((d.amount or Decimal("0")) for d in deliveries) if deliveries else Decimal("0")
        )
        total_records = len(productions)
        avg_per_record = (
            total_liters_produced / total_records if total_records > 0 else Decimal("0")
        )

        # Per cow and day: what a small farm compares from one period to the next
        cow_days, avg_milking_cows, avg_per_cow_day = self._cow_day_stats(productions)

        # Calculate difference (milk retained/lost)
        retention_difference = total_liters_produced - total_liters_delivered
        retention_percentage = (
            (total_liters_delivered / total_liters_produced * 100)
            if total_liters_produced > 0
            else Decimal("0")
        )

        # Group by period
        period_production_data = self._group_by_period(productions, request.period)
        period_delivery_data = self._group_deliveries_by_period(deliveries, request.period)

        # Get animals data for top producers (apply animal filters if any)
        animals = await uow.animals.list(tenant_id)
        if animal_ids is not None:
            animals = [a for a in animals if a.id in animal_ids]
        animals_dict = {a.id: a for a in animals}
        # Map of primary photo urls per animal and full photo list
        primary_by_animal: dict[UUID, tuple[str | None, str | None]] = {}
        photos_by_animal: dict[UUID, list[dict]] = {}
        for animal in animals:
            try:
                attachments = await uow.attachments.list_for_owner(
                    tenant_id, OwnerType.ANIMAL, animal.id
                )
            except Exception:
                attachments = []
            primary = next((a for a in attachments if getattr(a, "is_primary", False)), None)
            signed_url: str | None = None
            if primary and storage_service:
                try:
                    signed_url = await storage_service.get_public_url(primary.storage_key)
                except Exception:
                    signed_url = None
            primary_by_animal[animal.id] = (
                primary.storage_key if primary else None,
                signed_url,
            )
            photos_payload: list[dict] = []
            for att in attachments:
                att_signed = None
                if storage_service:
                    try:
                        att_signed = await storage_service.get_public_url(att.storage_key)
                    except Exception:
                        att_signed = None
                photos_payload.append(
                    {
                        "url": att.storage_key,
                        "signed_url": att_signed,
                        "is_primary": getattr(att, "is_primary", False),
                    }
                )
            photos_by_animal[animal.id] = photos_payload

        # Calculate top producers
        animal_totals = {}
        for prod in productions:
            if prod.animal_id:
                if prod.animal_id not in animal_totals:
                    animal_totals[prod.animal_id] = Decimal("0")
                animal_totals[prod.animal_id] += prod.volume_l

        # Restrict animals considered in the report: only LACTATING or with production in period
        try:
            all_statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
            status_code_by_id = {s.id: s.code for s in all_statuses}
        except Exception:
            status_code_by_id = {}

        produced_ids = set(animal_totals.keys())
        animals = [
            a
            for a in animals
            if (status_code_by_id.get(getattr(a, "status_id", None)) == "LACTATING")
            or (a.id in produced_ids)
        ]
        animals_dict = {a.id: a for a in animals}

        # Compute unique production days per animal in the selected period
        from datetime import date as _date

        days_per_animal: dict[UUID, set[_date]] = {}
        for prod in productions:
            if prod.animal_id and getattr(prod, "date", None):
                days_per_animal.setdefault(prod.animal_id, set()).add(prod.date)

        period_days_inclusive = (request.date_to - request.date_from).days + 1

        top_producers = []
        for animal_id, total_liters in sorted(
            animal_totals.items(), key=lambda x: x[1], reverse=True
        )[:3]:
            animal = animals_dict.get(animal_id)
            if animal:
                # Prefer average over actual unique production days for
                # this animal; fallback to inclusive period days
                days_count = len(days_per_animal.get(animal_id, set())) or period_days_inclusive
                avg_per_day = (total_liters / days_count) if days_count > 0 else Decimal("0")
                photo_key, signed = primary_by_animal.get(animal_id, (None, None))
                top_producers.append(
                    {
                        "animal_name": animal.name,
                        "animal_tag": animal.tag,
                        "total_liters": total_liters,
                        "avg_per_day": avg_per_day,
                        "photos": photos_by_animal.get(animal_id, []),
                        "primary_photo_url": photo_key,
                        "primary_photo_signed_url": signed,
                    }
                )

        if request.format == "json":
            # Build daily production by animal matrix
            daily_by_animal = {}
            for prod in productions:
                if prod.animal_id:
                    date_key = prod.date.strftime("%d/%m") if prod.date else "Unknown"
                    animal_id = str(prod.animal_id)

                    if date_key not in daily_by_animal:
                        daily_by_animal[date_key] = {}

                    if animal_id not in daily_by_animal[date_key]:
                        daily_by_animal[date_key][animal_id] = {
                            "weight_lb": 0.0,
                            "total_liters": 0.0,
                        }

                    # Sum weight (input_quantity) and liters
                    if hasattr(prod, "input_quantity") and prod.input_quantity:
                        daily_by_animal[date_key][animal_id]["weight_lb"] += float(
                            prod.input_quantity
                        )
                    daily_by_animal[date_key][animal_id]["total_liters"] += float(prod.volume_l)

            # Build animal info list for table headers
            animal_info = []
            for animal_id, animal in animals_dict.items():
                # Only include animals that have production in this period
                has_production = any(
                    str(animal_id) in daily_data for daily_data in daily_by_animal.values()
                )
                if has_production:
                    photo_key, signed = primary_by_animal.get(animal_id, (None, None))
                    animal_info.append(
                        {
                            "id": str(animal_id),
                            "tag": animal.tag,
                            "name": animal.name,
                            "primary_photo_url": photo_key,
                            "primary_photo_signed_url": signed,
                            "photos": photos_by_animal.get(animal_id, []),
                        }
                    )

            # Sort animals by tag
            animal_info.sort(key=lambda x: x["tag"])

            # Compute suggested Y-axis domains (frontend hint)
            if period_production_data or period_delivery_data:
                all_liters_values = list(period_production_data.values()) + list(
                    period_delivery_data.values()
                )
                if all_liters_values:
                    try:
                        liters_min_val = float(min(all_liters_values))
                        liters_max_val = float(max(all_liters_values))
                        # Add padding like frontend (±10 liters, floor at 0)
                        suggested_liters_min = max(0.0, float(int(liters_min_val - 10)))
                        suggested_liters_max = float(int(liters_max_val + 10))
                        chart_suggestions = {
                            "liters_axis": {
                                "min": suggested_liters_min,
                                "max": suggested_liters_max,
                            }
                        }
                    except Exception:
                        chart_suggestions = None
                else:
                    chart_suggestions = None
            else:
                chart_suggestions = None

            data = {
                "summary": {
                    "total_liters_produced": float(total_liters_produced),
                    "discarded_withdrawal_liters": float(discarded_withdrawal),
                    "sellable_liters": float(total_liters_produced - discarded_withdrawal),
                    "total_liters_delivered": float(total_liters_delivered),
                    "retention_difference": float(retention_difference),
                    "retention_percentage": float(retention_percentage),
                    "total_records": total_records,
                    "avg_per_record": float(avg_per_record),
                    "delivery_revenue": float(total_revenue),
                    "cow_days": cow_days,
                    "avg_milking_cows": float(avg_milking_cows),
                    "avg_per_cow_day": float(avg_per_cow_day),
                    "period_from": request.date_from.isoformat(),
                    "period_to": request.date_to.isoformat(),
                    "period_days": period_days_inclusive,
                },
                "period_production_data": {k: float(v) for k, v in period_production_data.items()},
                "period_delivery_data": {k: float(v) for k, v in period_delivery_data.items()},
                # What the buyers paid, per period (same figure as the financial report)
                "period_delivery_revenue": {
                    k: float(v)
                    for k, v in self._group_financial_by_period(deliveries, request.period).items()
                },
                "top_producers": [
                    {
                        "animal_name": tp["animal_name"],
                        "animal_tag": tp["animal_tag"],
                        "total_liters": float(tp["total_liters"]),
                        "avg_per_day": float(tp["avg_per_day"]),
                        "primary_photo_url": tp.get("primary_photo_url"),
                        "primary_photo_signed_url": tp.get("primary_photo_signed_url"),
                    }
                    for tp in top_producers
                ],
                "daily_by_animal": daily_by_animal,
                "animals": animal_info,
                "chart_suggestions": chart_suggestions,
            }
            if not include_money:
                data["summary"].pop("delivery_revenue")
                data.pop("period_delivery_revenue")
            # Normalize floats to 2 decimals across data
            data = ReportService._round_floats(data, 2)
            return ReportResponse(
                report_id=report_id,
                title="Reporte de Producción",
                generated_at=datetime.now(UTC).isoformat(),
                format="json",
                data=data,
                file_name=f"produccion_{request.date_from}_{request.date_to}.json",
            )

        # Generate PDF
        elements = []

        # Header
        title = "Reporte de Producción de Leche"
        subtitle = (
            f"Período: {request.date_from.strftime('%d/%m/%Y')} - "
            f"{request.date_to.strftime('%d/%m/%Y')}"
        )
        elements.extend(self.pdf_generator.create_header(title, subtitle))

        # KPIs section
        kpis = {
            "total_liters_produced": total_liters_produced,
            "discarded_withdrawal_liters": Decimal(str(discarded_withdrawal)),
            "total_liters_delivered": total_liters_delivered,
            "retention_difference": retention_difference,
            **({"total_revenue": total_revenue} if include_money else {}),
            "avg_milking_cows": avg_milking_cows,
            "avg_per_cow_day": avg_per_cow_day,
            "period_days": (request.date_to - request.date_from).days + 1,
        }
        elements.extend(self.pdf_generator.create_kpi_section("Resumen Ejecutivo", kpis))

        # Combined Production vs Delivery chart
        if period_production_data or period_delivery_data:
            # If many daily points, group to improve readability
            chart_period = request.period
            if request.period == "daily":
                period_days_inclusive = (request.date_to - request.date_from).days + 1
                # Heuristics: >45 días -> mensual, >21 -> semanal
                if period_days_inclusive > 45:
                    chart_period = "monthly"
                elif period_days_inclusive > 21:
                    chart_period = "weekly"

            # Re-group for chart if period was adjusted
            if chart_period != request.period:
                chart_production = self._group_by_period(productions, chart_period)
                chart_delivery = self._group_deliveries_by_period(deliveries, chart_period)
            else:
                chart_production = period_production_data
                chart_delivery = period_delivery_data

            elements.extend(
                self.pdf_generator.create_combined_chart_section(
                    f"Producción y Entregas por {chart_period.title()}",
                    {k: float(v) for k, v in chart_production.items()},
                    {k: float(v) for k, v in chart_delivery.items()},
                )
            )

        # Top producers table
        if top_producers:
            columns = ["Animal", "Etiqueta", "Total Litros", "Promedio/Día"]
            table_data = []
            for producer in top_producers:
                table_data.append(
                    {
                        "animal": producer["animal_name"],
                        "etiqueta": producer["animal_tag"],
                        "total_litros": producer["total_liters"],
                        "promedio/día": producer["avg_per_day"],
                    }
                )

            # Start Top 3 section on a new page to avoid orphaned title
            from reportlab.platypus import PageBreak

            elements.append(PageBreak())
            elements.extend(
                self.pdf_generator.create_table_section(
                    "Top 3 Animales Productores", table_data, columns
                )
            )

        # Full animal production list ordered by tag
        full_list = []
        for animal in sorted(animals, key=lambda a: a.tag or ""):
            total_liters = animal_totals.get(animal.id, Decimal("0"))
            avg_per_day = (
                total_liters / ((request.date_to - request.date_from).days + 1)
                if (request.date_to and request.date_from)
                else Decimal("0")
            )
            full_list.append(
                {
                    "animal": animal.name,
                    "etiqueta": animal.tag,
                    "total_litros": total_liters,
                    "promedio/día": avg_per_day,
                }
            )

        if full_list:
            elements.extend(
                self.pdf_generator.create_table_section(
                    "Producción por Animal (Completo)",
                    full_list,
                    ["Animal", "Etiqueta", "Total Litros", "Promedio/Día"],
                )
            )

        # Daily detail matrix (dates as rows, animals as columns)
        try:
            # Start Daily Detail on a new page
            try:
                from reportlab.platypus import PageBreak

                elements.append(PageBreak())
            except Exception:
                pass

            # Build daily_by_animal similar to JSON branch
            daily_by_animal: dict[str, dict[str, dict[str, float]]] = {}
            for prod in productions:
                if prod.animal_id and prod.date:
                    date_key = prod.date.strftime("%d/%m")
                    aid = str(prod.animal_id)
                    if date_key not in daily_by_animal:
                        daily_by_animal[date_key] = {}
                    if aid not in daily_by_animal[date_key]:
                        daily_by_animal[date_key][aid] = {"weight_lb": 0.0, "total_liters": 0.0}
                    if hasattr(prod, "input_quantity") and prod.input_quantity:
                        daily_by_animal[date_key][aid]["weight_lb"] += float(prod.input_quantity)
                    daily_by_animal[date_key][aid]["total_liters"] += float(prod.volume_l)

            # Build animal headers ordered by tag
            animals_sorted = sorted(animals, key=lambda a: a.tag or "")
            headers_animals = [
                {"tag": a.tag or "-", "name": a.name or "-", "id": str(a.id)}
                for a in animals_sorted
            ]
            animal_ids_in_order = [h["id"] for h in headers_animals]

            # Default price per liter from tenant settings (fallback to 0)
            try:
                cfg = await uow.tenant_config.get(tenant_id)
                unit_price = (
                    float(cfg.default_price_per_l)
                    if cfg and cfg.default_price_per_l is not None
                    else 0.0
                )
                currency_label = getattr(cfg, "default_currency", "USD")
            except Exception:
                unit_price = 0.0
                currency_label = "USD"
            if not include_money:
                unit_price = 0.0

            def money_line(value: float) -> str:
                return f"<br/>{value:,.2f} {currency_label}" if unit_price > 0 else ""

            # Chunk columns to simulate tabs if many animals (target 6 per section on PDF)
            chunk_size = 6
            headers_full = headers_animals
            headers_chunks = [
                headers_full[i : i + chunk_size] for i in range(0, len(headers_full), chunk_size)
            ]

            # Accumulator for summary across all sections (per date)
            totals_by_date: dict[str, dict[str, float]] = {}

            for idx, headers_chunk in enumerate(headers_chunks, start=1):
                animal_ids_in_order = [h["id"] for h in headers_chunk]

                rows_matrix = []
                total_revenue_all = 0.0
                total_liters_all = 0.0
                per_animal_totals = [0.0 for _ in animal_ids_in_order]

                for date_key in sorted(daily_by_animal.keys()):
                    cells = []
                    row_total = 0.0
                    for i, aid in enumerate(animal_ids_in_order):
                        metrics = daily_by_animal[date_key].get(aid)
                        if metrics:
                            row_total += metrics["total_liters"]
                            per_animal_totals[i] += metrics["total_liters"]
                            cells.append(
                                f"({metrics['weight_lb']:.2f})<br/>{metrics['total_liters']:.2f}L"
                            )
                        else:
                            cells.append("")
                    revenue_value = row_total * unit_price
                    total_revenue_all += revenue_value
                    total_liters_all += row_total
                    # Accumulate totals across all sections
                    agg = totals_by_date.setdefault(date_key, {"liters": 0.0, "revenue": 0.0})
                    agg["liters"] += row_total
                    agg["revenue"] += revenue_value
                    rows_matrix.append(
                        {
                            "date_label": date_key,
                            "cells": cells,
                            "summary": f"{row_total:.2f}L{money_line(revenue_value)}",
                        }
                    )

                if rows_matrix:
                    # Per-animal totals with revenue on second line
                    total_cells = [
                        (
                            f"{v:.2f}L"
                            + (
                                f"<br/>{(v * unit_price):,.2f} {currency_label}"
                                if unit_price > 0
                                else ""
                            )
                        )
                        for v in per_animal_totals
                    ]
                    rows_matrix.append(
                        {
                            "date_label": "Totales",
                            "cells": total_cells,
                            "summary": f"{total_liters_all:.2f}L{money_line(total_revenue_all)}",
                            "is_total": True,
                        }
                    )

                    title = "Detalle Diario (Peso/Volumen por Animal)"
                    if len(headers_chunks) > 1:
                        title += f" - Sección {idx}/{len(headers_chunks)}"
                    elements.extend(
                        self.pdf_generator.create_daily_detail_matrix(
                            title,
                            headers_chunk,
                            rows_matrix,
                        )
                    )
            # Add summary section if more than one chunk/section
            if len(headers_chunks) > 1 and totals_by_date and unit_price > 0:
                # Build per-day rows
                summary_rows = [
                    {
                        "fecha": date_key,
                        "total_litros": round(vals["liters"], 2),
                        "ingresos": f"{vals['revenue']:,.2f} {currency_label}",
                    }
                    for date_key, vals in sorted(totals_by_date.items(), key=lambda x: x[0])
                ]
                # Add totals row at the end: number of days, total liters, total revenue
                days_count = len(summary_rows)
                total_liters_sum = (
                    sum(r["total_litros"] for r in summary_rows) if summary_rows else 0.0
                )
                total_revenue_sum = (
                    sum(
                        float(str(r["ingresos"]).split(" ")[0].replace(",", ""))
                        for r in summary_rows
                    )
                    if summary_rows
                    else 0.0
                )
                summary_rows.append(
                    {
                        "fecha": f"Totales ({days_count} días)",
                        "total_litros": round(total_liters_sum, 2),
                        "ingresos": f"{total_revenue_sum:,.2f} {currency_label}",
                        "is_total": True,
                    }
                )
                elements.extend(
                    self.pdf_generator.create_table_section(
                        "Detalle Diario - Resumen por Fecha",
                        summary_rows,
                        ["Fecha", "Total Litros", "Ingresos"],
                    )
                )
        except Exception:
            # Do not fail PDF generation if matrix fails
            pass

        pdf_content = self.pdf_generator.generate_pdf(elements)

        # File name: prd_dd-mm_dd-mm_HH'H'mm
        now = datetime.now(UTC)
        file_name = (
            f"prd_{request.date_from.strftime('%d-%m')}_{request.date_to.strftime('%d-%m')}_"
            f"{now.strftime('%H')}H{now.strftime('%M')}\.pdf"
        )

        return ReportResponse(
            report_id=report_id,
            title="Reporte de Producción",
            generated_at=datetime.now(UTC).isoformat(),
            format="pdf",
            content=pdf_content,
            file_name=file_name,
        )

    async def generate_financial_report(
        self, tenant_id: UUID, request: ReportRequest, uow: UnitOfWork
    ) -> ReportResponse:
        """Generate financial report"""
        report_id = str(uuid.uuid4())

        # Get production data with amounts
        productions = await uow.milk_productions.list(
            tenant_id, date_from=request.date_from, date_to=request.date_to, animal_id=None
        )

        # Get delivery data - handle if deliveries table doesn't exist or is empty
        try:
            deliveries = await uow.milk_deliveries.list(
                tenant_id, date_from=request.date_from, date_to=request.date_to, buyer_id=None
            )
            # Apply buyer filters if provided
            if request.filters and request.filters.buyer_ids:
                buyer_id_set = set(request.filters.buyer_ids)
                deliveries = [d for d in deliveries if getattr(d, "buyer_id", None) in buyer_id_set]
        except Exception:
            # If deliveries not available, use empty list
            deliveries = []

        # Revenue is what was sold: the deliveries. The value of the milk
        # produced (sellable only: milk in withdrawal is left out) is an
        # estimate, reported apart and used as revenue only when the period
        # has no deliveries. Adding both counted the same milk twice.
        from src.application.services.milk_withdrawal import (
            in_withdrawal,
            load_withdrawal_spans,
            milk_by_day,
        )

        spans = await load_withdrawal_spans(
            uow,
            tenant_id,
            request.date_from,
            request.date_to,
            {p.animal_id for p in productions if p.animal_id},
        )
        milk = milk_by_day(productions, spans).values()
        production_revenue = sum((m.sellable_amount for m in milk), Decimal("0"))
        sellable_liters = sum((m.sellable for m in milk), Decimal("0"))
        delivery_revenue = sum(d.amount for d in deliveries) or Decimal("0")
        # Quality bonus / penalty of each delivery, live from the buyer's rules.
        from types import SimpleNamespace

        from src.application.services.milk_quality import delivery_quality, rules_by_buyer

        rules = rules_by_buyer(await uow.buyers.list(tenant_id))
        priced = [
            SimpleNamespace(
                date=d.date,
                buyer_id=d.buyer_id,
                amount=delivery_quality(d, rules.get(d.buyer_id)).amount_with_quality,
            )
            for d in deliveries
        ]
        delivery_revenue_with_quality = sum((d.amount for d in priced), Decimal("0"))
        quality_adjustment = delivery_revenue_with_quality - delivery_revenue
        revenue_source = "deliveries" if deliveries else "production_estimate"
        total_revenue = delivery_revenue_with_quality if deliveries else production_revenue

        total_liters_produced = sum(p.volume_l for p in productions)
        total_liters_delivered = sum(d.volume_l for d in deliveries)
        revenue_liters = total_liters_delivered if deliveries else sellable_liters

        avg_price_per_liter = total_revenue / revenue_liters if revenue_liters > 0 else Decimal("0")

        # Group revenue by period, from the same source as total_revenue
        sellable_productions = [
            p for p in productions if not in_withdrawal(spans, p.animal_id, p.date)
        ]
        period_revenue = self._group_financial_by_period(
            priced if deliveries else sellable_productions, request.period
        )

        # Group by buyers - handle if buyers table doesn't exist or is empty
        try:
            buyers = await uow.buyers.list(tenant_id)
            buyers_dict = {b.id: b for b in buyers}

            buyer_revenue = {}
            for delivery in priced:
                if delivery.buyer_id not in buyer_revenue:
                    buyer_revenue[delivery.buyer_id] = Decimal("0")
                buyer_revenue[delivery.buyer_id] += delivery.amount

            buyer_breakdown = []
            for buyer_id, revenue in buyer_revenue.items():
                buyer = buyers_dict.get(buyer_id)
                buyer_name = buyer.name if buyer else f"Comprador {str(buyer_id)[:8]}"
                buyer_breakdown.append(
                    {
                        "buyer_name": buyer_name,
                        "total_revenue": revenue,
                        "percentage": (revenue / total_revenue * 100)
                        if total_revenue > 0
                        else Decimal("0"),
                    }
                )

            buyer_breakdown.sort(key=lambda x: x["total_revenue"], reverse=True)
        except Exception:
            # If buyers not available, use empty list
            buyer_breakdown = []

        if request.format == "json":
            data = {
                "summary": {
                    "total_revenue": float(total_revenue),
                    "revenue_source": revenue_source,
                    "production_revenue": float(production_revenue),
                    "estimated_production_value": float(production_revenue),
                    "delivery_revenue": float(delivery_revenue),
                    "quality_adjustment": float(quality_adjustment),
                    "delivery_revenue_with_quality": float(delivery_revenue_with_quality),
                    "total_liters_produced": float(total_liters_produced),
                    "total_liters_delivered": float(total_liters_delivered),
                    "avg_price_per_liter": float(avg_price_per_liter),
                    "period_from": request.date_from.isoformat(),
                    "period_to": request.date_to.isoformat(),
                },
                "period_revenue": {k: float(v) for k, v in period_revenue.items()},
                "buyer_breakdown": [
                    {
                        "buyer_name": bb["buyer_name"],
                        "total_revenue": float(bb["total_revenue"]),
                        "percentage": float(bb["percentage"]),
                    }
                    for bb in buyer_breakdown
                ],
            }
            data = ReportService._round_floats(data, 2)
            return ReportResponse(
                report_id=report_id,
                title="Reporte Financiero",
                generated_at=datetime.now(UTC).isoformat(),
                format="json",
                data=data,
                file_name=f"financiero_{request.date_from}_{request.date_to}.json",
            )

        # Generate PDF
        elements = []

        # Header
        title = "Reporte Financiero"
        subtitle = (
            f"Período: {request.date_from.strftime('%d/%m/%Y')} - "
            f"{request.date_to.strftime('%d/%m/%Y')}"
        )
        elements.extend(self.pdf_generator.create_header(title, subtitle))

        # Financial KPIs
        kpis = {
            "total_revenue": total_revenue,
            "estimated_production_value": production_revenue,
            "delivery_revenue": delivery_revenue,
            "quality_adjustment": quality_adjustment,
            "total_liters_produced": total_liters_produced,
            "total_liters_delivered": total_liters_delivered,
            "avg_price_per_liter": avg_price_per_liter,
        }
        elements.extend(self.pdf_generator.create_kpi_section("Resumen Financiero", kpis))

        # Revenue chart by period
        if period_revenue:
            elements.extend(
                self.pdf_generator.create_chart_section(
                    f"Ingresos por {request.period.title()}",
                    {k: float(v) for k, v in period_revenue.items()},
                    "line",
                )
            )

        # Buyer breakdown table
        if buyer_breakdown:
            columns = ["Comprador", "Ingresos", "Porcentaje"]
            table_data = []
            for buyer in buyer_breakdown:
                table_data.append(
                    {
                        "comprador": buyer["buyer_name"],
                        "ingresos": buyer["total_revenue"],
                        "porcentaje": f"{buyer['percentage']:.1f}%",
                    }
                )

            elements.extend(
                self.pdf_generator.create_table_section(
                    "Ingresos por Comprador", table_data, columns
                )
            )

        pdf_content = self.pdf_generator.generate_pdf(elements)

        return ReportResponse(
            report_id=report_id,
            title="Reporte Financiero",
            generated_at=datetime.now(UTC).isoformat(),
            format="pdf",
            content=pdf_content,
            file_name=f"financiero_{request.date_from}_{request.date_to}.pdf",
        )

    async def generate_animals_report(
        self, tenant_id: UUID, request: ReportRequest, uow: UnitOfWork
    ) -> ReportResponse:
        """Generate animals report"""
        report_id = str(uuid.uuid4())

        # Get filtered animal IDs
        animal_ids = await self._get_filtered_animal_ids(tenant_id, request, uow)

        # Get animals data with filters
        if animal_ids is not None:
            # Filter specific animals
            all_animals = await uow.animals.list(tenant_id)
            animals = [a for a in all_animals if a.id in animal_ids]
        else:
            # Get all animals
            animals = await uow.animals.list(tenant_id)

        # Load statuses for this tenant (including system defaults) to resolve status names
        try:
            statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
            status_name_by_id = {s.id: s.get_name("es") for s in statuses}
            status_code_by_id = {s.id: s.code for s in statuses}
        except Exception:
            status_name_by_id = {}
            status_code_by_id = {}

        # Apply include_inactive filter
        # TODO: Update to use new status_id system
        # First, filter animals based on include_inactive setting
        if request.filters and not request.filters.include_inactive:
            # Filter out inactive animals before processing
            pass  # Will filter after status lookup

        # Filter animals by active/inactive status based on status codes
        # Inactive statuses: SOLD, DEAD, CULLED
        # All other statuses are considered active
        active_animals = []
        inactive_animals = []

        # Get all animal statuses to resolve status codes
        all_statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
        status_lookup = {status.id: status.code for status in all_statuses}

        for animal in animals:
            status_code = status_lookup.get(animal.status_id) if animal.status_id else None
            if status_code in INACTIVE_STATUS_CODES:
                inactive_animals.append(animal)
            else:
                active_animals.append(animal)

        # Apply include_inactive filter
        if request.filters and not request.filters.include_inactive:
            animals = active_animals  # Only include active animals
        else:
            animals = active_animals + inactive_animals  # Include all animals

        # Get production data for performance analysis
        if animal_ids is not None:
            # One query for the range, then keep the chosen animals (was one query per animal)
            wanted = set(animal_ids)
            productions = [
                p
                for p in await uow.milk_productions.list(
                    tenant_id, date_from=request.date_from, date_to=request.date_to, animal_id=None
                )
                if p.animal_id in wanted
            ]
        else:
            productions = await uow.milk_productions.list(
                tenant_id, date_from=request.date_from, date_to=request.date_to, animal_id=None
            )

        # Calculate animal performance
        animal_performance = {}
        milked_on: dict = {}
        for prod in productions:
            if prod.animal_id:
                if prod.animal_id not in animal_performance:
                    animal_performance[prod.animal_id] = {
                        "total_liters": Decimal("0"),
                        "records_count": 0,
                        "avg_per_record": Decimal("0"),
                    }
                animal_performance[prod.animal_id]["total_liters"] += prod.volume_l
                animal_performance[prod.animal_id]["records_count"] += 1
                if prod.volume_l:
                    milked_on.setdefault(prod.animal_id, set()).add(prod.date)

        # Calculate averages
        for animal_id, perf in animal_performance.items():
            if perf["records_count"] > 0:
                perf["avg_per_record"] = perf["total_liters"] / perf["records_count"]
            days = len(milked_on.get(animal_id, ()))
            perf["milking_days"] = days
            perf["avg_per_day"] = perf["total_liters"] / days if days else Decimal("0")

        # Create detailed animal list
        animal_details = []
        for animal in animals:
            perf = animal_performance.get(
                animal.id,
                {
                    "total_liters": Decimal("0"),
                    "records_count": 0,
                    "avg_per_record": Decimal("0"),
                    "milking_days": 0,
                    "avg_per_day": Decimal("0"),
                },
            )

            # Resolve status name and code from status_id if present
            status_display = "Sin estado"
            status_code = None
            if getattr(animal, "status_id", None):
                status_display = status_name_by_id.get(animal.status_id, "Sin estado")
                status_code = status_code_by_id.get(animal.status_id)

            animal_details.append(
                {
                    "name": animal.name,
                    "tag": animal.tag,
                    "status": status_display,
                    "status_code": status_code,
                    "total_liters": perf["total_liters"],
                    "records_count": perf["records_count"],
                    "avg_per_record": perf["avg_per_record"],
                    "milking_days": perf["milking_days"],
                    "avg_per_day": perf["avg_per_day"],
                }
            )

        # Sort by performance
        animal_details.sort(key=lambda x: x["total_liters"], reverse=True)

        milking = [d for d in animal_details if d["milking_days"]]
        cow_days = sum(d["milking_days"] for d in milking)
        milked_liters = sum((d["total_liters"] for d in milking), Decimal("0"))
        if request.format == "json":
            data = {
                "summary": {
                    # Counts always add up: total = in the herd + gone (sold, dead, culled)
                    "total_animals": len(active_animals) + len(inactive_animals),
                    "active_animals": len(active_animals),
                    "inactive_animals": len(inactive_animals),
                    "milking_animals": len(milking),
                    "avg_per_cow_day": float(milked_liters / cow_days) if cow_days else 0.0,
                    "period_from": request.date_from.isoformat(),
                    "period_to": request.date_to.isoformat(),
                },
                "animals": [
                    {
                        "name": ad["name"],
                        "tag": ad["tag"],
                        "status": ad["status"],
                        "status_code": ad.get("status_code"),
                        "total_liters": float(ad["total_liters"]),
                        "records_count": ad["records_count"],
                        "avg_per_record": float(ad["avg_per_record"]),
                        "milking_days": ad["milking_days"],
                        "avg_per_day": float(ad["avg_per_day"]),
                    }
                    for ad in animal_details
                ],
            }
            data = ReportService._round_floats(data, 2)
            return ReportResponse(
                report_id=report_id,
                title="Reporte de Animales",
                generated_at=datetime.now(UTC).isoformat(),
                format="json",
                data=data,
                file_name=f"animales_{request.date_from}_{request.date_to}.json",
            )

        # Generate PDF
        elements = []

        # Header
        title = "Reporte de Animales"
        subtitle = (
            f"Período: {request.date_from.strftime('%d/%m/%Y')} - "
            f"{request.date_to.strftime('%d/%m/%Y')}"
        )
        elements.extend(self.pdf_generator.create_header(title, subtitle))

        # Summary KPIs
        kpis = {
            "active_animals": len(active_animals),
            "inactive_animals": len(inactive_animals),
            "milking_animals": len(milking),
            "avg_per_cow_day": (milked_liters / cow_days) if cow_days else Decimal("0"),
        }
        elements.extend(self.pdf_generator.create_kpi_section("Resumen del Inventario", kpis))

        # Animals performance table
        columns = ["Nombre", "Etiqueta", "Estado", "Total Litros", "Días Ordeño", "Litros/Día"]
        table_data = []
        for animal in animal_details:
            table_data.append(
                {
                    "nombre": animal["name"],
                    "etiqueta": animal["tag"],
                    "estado": animal["status"],
                    "total_litros": animal["total_liters"],
                    "días_ordeño": animal["milking_days"],
                    "litros/día": animal["avg_per_day"],
                }
            )

        elements.extend(
            self.pdf_generator.create_table_section(
                "Rendimiento Individual por Animal", table_data, columns
            )
        )

        pdf_content = self.pdf_generator.generate_pdf(elements)

        return ReportResponse(
            report_id=report_id,
            title="Reporte de Animales",
            generated_at=datetime.now(UTC).isoformat(),
            format="pdf",
            content=pdf_content,
            file_name=f"animales_{request.date_from}_{request.date_to}.pdf",
        )

    @staticmethod
    def _cow_day_stats(productions: list) -> tuple[int, Decimal, Decimal]:
        """(cow-days milked, average cows milked per day, liters per cow per day)."""
        liters: dict[tuple, Decimal] = {}
        for p in productions:
            if p.animal_id and p.volume_l:
                key = (p.animal_id, p.date)
                liters[key] = liters.get(key, Decimal("0")) + p.volume_l
        cow_days = len(liters)
        days = len({d for _, d in liters})
        if not cow_days:
            return 0, Decimal("0"), Decimal("0")
        return cow_days, Decimal(cow_days) / days, sum(liters.values()) / cow_days

    def _group_by_period(self, productions: list, period: str) -> dict[str, Decimal]:
        """Group production data by period"""
        grouped = {}

        for prod in productions:
            if period == "daily":
                key = prod.date.strftime("%d/%m")
            elif period == "weekly":
                # Get week number
                week = prod.date.isocalendar()[1]
                key = f"Semana {week}"
            elif period == "monthly":
                key = prod.date.strftime("%m/%Y")
            else:
                key = prod.date.strftime("%d/%m")

            if key not in grouped:
                grouped[key] = Decimal("0")
            grouped[key] += prod.volume_l

        return grouped

    def _group_deliveries_by_period(self, deliveries: list, period: str) -> dict[str, Decimal]:
        """Group delivery data by period"""
        grouped = {}

        for delivery in deliveries:
            delivery_date = getattr(delivery, "date", getattr(delivery, "date_time", None))
            if not delivery_date:
                continue

            if hasattr(delivery_date, "date"):
                delivery_date = delivery_date.date()

            if period == "daily":
                key = delivery_date.strftime("%d/%m")
            elif period == "weekly":
                week = delivery_date.isocalendar()[1]
                key = f"Semana {week}"
            elif period == "monthly":
                key = delivery_date.strftime("%m/%Y")
            else:
                key = delivery_date.strftime("%d/%m")

            if key not in grouped:
                grouped[key] = Decimal("0")
            grouped[key] += delivery.volume_l

        return grouped

    def _group_financial_by_period(self, records: list, period: str) -> dict[str, Decimal]:
        """Group financial data by period"""
        grouped = {}

        for record in records:
            record_date = getattr(record, "date", getattr(record, "date_time", None))
            if not record_date:
                continue

            if hasattr(record_date, "date"):
                record_date = record_date.date()

            if period == "daily":
                key = record_date.strftime("%d/%m")
            elif period == "weekly":
                week = record_date.isocalendar()[1]
                key = f"Semana {week}"
            elif period == "monthly":
                key = record_date.strftime("%m/%Y")
            else:
                key = record_date.strftime("%d/%m")

            if key not in grouped:
                grouped[key] = Decimal("0")

            amount = getattr(record, "amount", Decimal("0"))
            if amount:
                grouped[key] += amount

        return grouped
