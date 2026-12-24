from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Request

from src.application.errors import PermissionDenied
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.export.xlsx import xlsx_response
from src.infrastructure.reports.pdf_generator import PDFGenerator
from src.infrastructure.reports.report_service import ReportService
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.exports import (
    animals_report_sheets,
    financial_report_sheets,
    health_report_sheets,
    margin_report_sheets,
    production_report_sheets,
)
from src.interfaces.http.schemas.reports import (
    ReportDefinition,
    ReportDefinitionsResponse,
    ReportParameter,
    ReportRequest,
    ReportResponse,
)

router = APIRouter(prefix="/reports", tags=["reports"])


def _as_json(request: ReportRequest) -> ReportRequest:
    """The same request answered as JSON (an Excel export is built from it)."""
    return request.model_copy(update={"format": "json"})


# Initialize report service
pdf_generator = PDFGenerator()
report_service = ReportService(pdf_generator)


@router.get("/definitions", response_model=ReportDefinitionsResponse)
async def get_report_definitions(
    context: AuthContext = Depends(get_auth_context),
) -> ReportDefinitionsResponse:
    """Get available report definitions"""

    reports = [
        ReportDefinition(
            id="production",
            title="Reporte de Producción",
            description="Análisis de producción diaria, semanal y mensual de leche",
            parameters=[
                ReportParameter(name="date_from", type="date", required=True),
                ReportParameter(name="date_to", type="date", required=True),
                ReportParameter(
                    name="period",
                    type="select",
                    required=False,
                    options=["daily", "weekly", "monthly"],
                    default_value="daily",
                ),
                ReportParameter(
                    name="format",
                    type="select",
                    required=False,
                    options=["pdf", "json", "xlsx"],
                    default_value="pdf",
                ),
                # Advanced filters
                ReportParameter(name="animal_ids", type="multi_select", required=False),
                ReportParameter(name="labels", type="multi_select", required=False),
                ReportParameter(name="breed_ids", type="multi_select", required=False),
                ReportParameter(name="lot_ids", type="multi_select", required=False),
                ReportParameter(name="status_ids", type="multi_select", required=False),
                ReportParameter(name="buyer_ids", type="multi_select", required=False),
                ReportParameter(
                    name="include_inactive", type="boolean", required=False, default_value=False
                ),
            ],
            formats=["pdf", "json", "xlsx"],
        ),
        ReportDefinition(
            id="financial",
            title="Reporte Financiero",
            description="Ingresos, gastos y rentabilidad por período",
            parameters=[
                ReportParameter(name="date_from", type="date", required=True),
                ReportParameter(name="date_to", type="date", required=True),
                ReportParameter(
                    name="period",
                    type="select",
                    required=False,
                    options=["daily", "weekly", "monthly"],
                    default_value="daily",
                ),
                ReportParameter(
                    name="format",
                    type="select",
                    required=False,
                    options=["pdf", "json", "xlsx"],
                    default_value="pdf",
                ),
                # Advanced filters
                ReportParameter(name="buyer_ids", type="multi_select", required=False),
                ReportParameter(name="animal_ids", type="multi_select", required=False),
                ReportParameter(name="labels", type="multi_select", required=False),
                ReportParameter(name="breed_ids", type="multi_select", required=False),
                ReportParameter(name="lot_ids", type="multi_select", required=False),
                ReportParameter(name="status_ids", type="multi_select", required=False),
                ReportParameter(
                    name="include_inactive", type="boolean", required=False, default_value=False
                ),
            ],
            formats=["pdf", "json", "xlsx"],
        ),
        ReportDefinition(
            id="animals",
            title="Reporte de Animales",
            description="Inventario, rendimiento y estadísticas del ganado",
            parameters=[
                ReportParameter(name="date_from", type="date", required=True),
                ReportParameter(name="date_to", type="date", required=True),
                ReportParameter(
                    name="format",
                    type="select",
                    required=False,
                    options=["pdf", "json"],
                    default_value="pdf",
                ),
                # Advanced filters
                ReportParameter(name="animal_ids", type="multi_select", required=False),
                ReportParameter(name="labels", type="multi_select", required=False),
                ReportParameter(name="breed_ids", type="multi_select", required=False),
                ReportParameter(name="lot_ids", type="multi_select", required=False),
                ReportParameter(name="status_ids", type="multi_select", required=False),
                ReportParameter(
                    name="include_inactive", type="boolean", required=False, default_value=False
                ),
            ],
            formats=["pdf", "json"],
        ),
        ReportDefinition(
            id="health",
            title="Reporte de Salud",
            description="Estado sanitario del ganado y tratamientos aplicados",
            parameters=[
                ReportParameter(name="date_from", type="date", required=True),
                ReportParameter(name="date_to", type="date", required=True),
                ReportParameter(
                    name="format",
                    type="select",
                    required=False,
                    options=["pdf", "json", "xlsx"],
                    default_value="pdf",
                ),
                ReportParameter(name="animal_ids", type="multi_select", required=False),
                ReportParameter(name="labels", type="multi_select", required=False),
                ReportParameter(name="breed_ids", type="multi_select", required=False),
                ReportParameter(name="lot_ids", type="multi_select", required=False),
                ReportParameter(name="status_ids", type="multi_select", required=False),
            ],
            formats=["pdf", "json", "xlsx"],
        ),
    ]

    return ReportDefinitionsResponse(reports=reports)


@router.post("/production", response_model=ReportResponse)
async def generate_production_report(
    payload: ReportRequest,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> ReportResponse:
    """Production report (not for vets; amounts only for ADMIN)."""
    if not context.role.can_see_farm_reports():
        raise PermissionDenied("Role not allowed to generate reports")

    # Validate date range
    if payload.date_from > payload.date_to:
        from src.application.errors import ValidationError

        raise ValidationError("date_from must be before or equal to date_to")

    # Validate date range is not too large (max 1 year)
    from datetime import timedelta

    if (payload.date_to - payload.date_from) > timedelta(days=365):
        from src.application.errors import ValidationError

        raise ValidationError("Date range cannot exceed 365 days")

    async with uow:
        storage_svc = getattr(getattr(request.app, "state", None), "storage_service", None)
        if payload.format == "xlsx":
            report = await report_service.generate_production_report(
                context.tenant_id,
                _as_json(payload),
                uow,
                storage_service=None,
                include_money=context.role.can_see_money(),
            )
            return xlsx_response(
                f"produccion_{payload.date_from}_{payload.date_to}",
                production_report_sheets(
                    report.data, payload.period, payload.date_from, payload.date_to
                ),
            )
        return await report_service.generate_production_report(
            context.tenant_id,
            payload,
            uow,
            storage_service=storage_svc,
            include_money=context.role.can_see_money(),
        )


@router.post("/financial", response_model=ReportResponse)
async def generate_financial_report(
    request: ReportRequest,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> ReportResponse:
    """Financial report (ADMIN)."""
    if not context.role.can_see_money():
        raise PermissionDenied("Role not allowed to see financial data")
    if not context.role.can_read():
        raise PermissionDenied("Role not allowed to generate reports")

    # Validate date range
    if request.date_from > request.date_to:
        from src.application.errors import ValidationError

        raise ValidationError("date_from must be before or equal to date_to")

    from datetime import timedelta

    if (request.date_to - request.date_from) > timedelta(days=365):
        from src.application.errors import ValidationError

        raise ValidationError("Date range cannot exceed 365 days")

    async with uow:
        if request.format == "xlsx":
            report = await report_service.generate_financial_report(
                context.tenant_id, _as_json(request), uow
            )
            return xlsx_response(
                f"financiero_{request.date_from}_{request.date_to}",
                financial_report_sheets(
                    report.data, request.period, request.date_from, request.date_to
                ),
            )
        return await report_service.generate_financial_report(context.tenant_id, request, uow)


@router.post("/animals", response_model=ReportResponse)
async def generate_animals_report(
    request: ReportRequest,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> ReportResponse:
    """Animals report (not for vets)."""
    if not context.role.can_see_farm_reports():
        raise PermissionDenied("Role not allowed to generate reports")
    # Validate date range
    if request.date_from > request.date_to:
        from src.application.errors import ValidationError

        raise ValidationError("date_from must be before or equal to date_to")

    from datetime import timedelta

    if (request.date_to - request.date_from) > timedelta(days=365):
        from src.application.errors import ValidationError

        raise ValidationError("Date range cannot exceed 365 days")

    async with uow:
        if request.format == "xlsx":
            report = await report_service.generate_animals_report(
                context.tenant_id, _as_json(request), uow
            )
            return xlsx_response(
                f"animales_{request.date_from}_{request.date_to}",
                animals_report_sheets(report.data),
            )
        return await report_service.generate_animals_report(context.tenant_id, request, uow)


@router.post("/health", response_model=ReportResponse)
async def generate_health_report(
    request: ReportRequest,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> ReportResponse:
    """Health events of the range by type, active withdrawals, udder and protocols due
    (all roles; costs not for WORKER)."""
    if not context.role.can_read():
        raise PermissionDenied("Role not allowed to generate reports")
    from datetime import timedelta

    from src.application.errors import ValidationError
    from src.infrastructure.reports.health_report import generate_health_report

    if request.date_from > request.date_to:
        raise ValidationError("date_from must be before or equal to date_to")
    if (request.date_to - request.date_from) > timedelta(days=365):
        raise ValidationError("Date range cannot exceed 365 days")

    include_cost = context.role.can_write_health()
    async with uow:
        if request.format == "xlsx":
            report = await generate_health_report(
                report_service, context.tenant_id, _as_json(request), uow, include_cost
            )
            return xlsx_response(
                f"salud_{request.date_from}_{request.date_to}", health_report_sheets(report.data)
            )
        return await generate_health_report(
            report_service, context.tenant_id, request, uow, include_cost
        )


@router.post("/export-all", response_model=list[ReportResponse])
async def export_all_reports(
    date_from: date,
    date_to: date,
    request: Request,
    format: Literal["pdf", "json"] = "pdf",
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> list[ReportResponse]:
    """Export all reports (the financial one included: ADMIN)"""
    if not context.role.can_see_money():
        raise PermissionDenied("Role not allowed to generate reports")

    report_request = ReportRequest(date_from=date_from, date_to=date_to, format=format)

    async with uow:
        storage_svc = getattr(getattr(request.app, "state", None), "storage_service", None)
        # Generate all reports concurrently
        tasks = [
            report_service.generate_production_report(
                context.tenant_id, report_request, uow, storage_service=storage_svc
            ),
            report_service.generate_financial_report(context.tenant_id, report_request, uow),
            report_service.generate_animals_report(context.tenant_id, report_request, uow),
        ]
        from src.infrastructure.reports.health_report import generate_health_report

        tasks.append(generate_health_report(report_service, context.tenant_id, report_request, uow))

        # One session: run them one after the other (an AsyncSession cannot
        # serve concurrent queries).
        reports = [await t for t in tasks]

    return reports


@router.get("/margin")
async def get_margin_report(
    date_from: date,
    date_to: date,
    format: Literal["json", "xlsx"] = "json",
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> dict:
    """Monthly income over feed cost (IOFC) and margin, per liter and per milking
    cow per day, and per lot when costs are assigned to lots (ADMIN).
    See application.services.margin for the formulas."""
    from datetime import timedelta

    from src.application.errors import ValidationError
    from src.application.services.margin import load_margin

    if not context.role.can_manage_costs():
        raise PermissionDenied("Role not allowed to see the margin report")
    if date_from > date_to:
        raise ValidationError("date_from must be before or equal to date_to")
    if (date_to - date_from) > timedelta(days=366):
        raise ValidationError("Date range cannot exceed 366 days")
    data = await load_margin(uow, context.tenant_id, date_from, date_to)
    if format == "xlsx":
        return xlsx_response(f"margen_{date_from}_{date_to}", margin_report_sheets(data))
    return data


def _check_range(date_from: date, date_to: date) -> None:
    from datetime import timedelta

    from src.application.errors import ValidationError

    if date_from > date_to:
        raise ValidationError("date_from must be before or equal to date_to")
    if (date_to - date_from) > timedelta(days=366 * 3):
        raise ValidationError("Date range cannot exceed 3 years")


@router.get("/herd")
async def get_herd_report(
    date_from: date,
    date_to: date,
    format: Literal["json", "xlsx"] = "json",
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> dict:
    """Hato: stock by category, monthly entries and exits, mortality and weaning
    (not for vets; see application.services.herd_report)."""
    from dataclasses import asdict

    from src.application.services.herd_report import build_herd_report
    from src.interfaces.http.exports import herd_report_sheets

    if not context.role.can_see_farm_reports():
        raise PermissionDenied("Role not allowed to generate reports")
    _check_range(date_from, date_to)
    report = await build_herd_report(uow, context.tenant_id, date_from, date_to)
    data = asdict(report)
    for row, obj in zip(data["by_category"], report.by_category, strict=True):
        row["avg_kg"] = obj.avg_kg
    data["death_causes"] = [{"cause": c, "count": n} for c, n in report.death_causes]
    if format == "xlsx":
        return xlsx_response(f"hato_{date_from}_{date_to}", herd_report_sheets(data))
    return data


@router.get("/beef")
async def get_beef_report(
    date_from: date,
    date_to: date,
    format: Literal["json", "xlsx"] = "json",
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> dict:
    """Carne: the herd's value today and the result of the animals sold in the
    range, per animal and per lot (ADMIN; see application.services.beef)."""
    from dataclasses import asdict

    from src.application.services.beef import profitability, value_herd
    from src.interfaces.http.exports import beef_report_sheets
    from src.utils.datetime_tz import local_today

    if not context.role.can_see_money():
        raise PermissionDenied("Role not allowed to see financial data")
    _check_range(date_from, date_to)
    data = {
        "valuation": asdict(await value_herd(uow, context.tenant_id, local_today())),
        "profitability": asdict(await profitability(uow, context.tenant_id, date_from, date_to)),
    }
    if format == "xlsx":
        return xlsx_response(f"carne_{date_from}_{date_to}", beef_report_sheets(data))
    return data
