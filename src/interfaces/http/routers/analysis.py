"""Phase 4 analysis endpoints under /dashboard (live computations)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query

from src.application.errors import ValidationError
from src.application.services.repro_kpis import DEFAULT_VWP_DAYS, Rate, load_extended_kpis
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.analysis import (
    AvgDays,
    ConceptionRateGroup,
    ExtendedReproductionKPIsResponse,
    HeatCycleRow,
    RateSummary,
    ServicesPerConception,
)
from src.utils.datetime_tz import local_today

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _groups(rates: list[Rate]) -> list[ConceptionRateGroup]:
    return [
        ConceptionRateGroup(
            key=r.key,
            label=r.label,
            services=r.services,
            confirmed=r.confirmed,
            rate_pct=r.rate_pct,
        )
        for r in rates
    ]


@router.get("/reproduction-kpis/extended", response_model=ExtendedReproductionKPIsResponse)
async def get_extended_reproduction_kpis(
    date_from: date = Query(...),
    date_to: date = Query(...),
    vwp_days: int = Query(DEFAULT_VWP_DAYS, ge=0, le=200),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> ExtendedReproductionKPIsResponse:
    """Calving interval, days open, services per conception, conception rate by
    sire / technician, 21-day heat detection and pregnancy rates (see
    application.services.repro_kpis for the formulas)."""
    if date_from > date_to:
        raise ValidationError("date_from must be before or equal to date_to")
    if (date_to - date_from).days > 731:
        raise ValidationError("Date range cannot exceed 2 years")
    k = await load_extended_kpis(
        uow, context.tenant_id, date_from, date_to, local_today(), vwp_days
    )
    return ExtendedReproductionKPIsResponse(
        date_from=date_from,
        date_to=date_to,
        vwp_days=vwp_days,
        calving_interval=AvgDays(avg_days=k.calving_interval_avg, count=len(k.calving_intervals)),
        days_open=AvgDays(avg_days=k.days_open_avg, count=len(k.days_open)),
        services_per_conception=ServicesPerConception(
            value=k.services_per_conception,
            services=k.resolved_services,
            conceptions=k.confirmed_services,
        ),
        conception_rate_pct=k.conception_rate_pct,
        conception_by_sire=_groups(k.by_sire),
        conception_by_technician=_groups(k.by_technician),
        heat_detection_rate=RateSummary(
            value_pct=k.heat_detection_rate_pct,
            eligible=k.eligible_total,
            count=k.bred_total,
            cycles=len(k.cycles),
        ),
        pregnancy_rate_21d=RateSummary(
            value_pct=k.pregnancy_rate_pct,
            eligible=k.pr_eligible_total,
            count=k.pregnant_total,
            cycles=sum(1 for c in k.cycles if c.counts_for_pr),
        ),
        cycles=[
            HeatCycleRow(
                start=c.start,
                end=c.end,
                eligible=c.eligible,
                bred=c.bred,
                pregnant=c.pregnant,
                counts_for_pregnancy_rate=c.counts_for_pr,
            )
            for c in k.cycles
        ],
    )
