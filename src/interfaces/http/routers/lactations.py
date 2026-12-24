from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from src.application.use_cases.animals import list_lactations
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.money import hide_money
from src.interfaces.http.schemas.analysis import (
    CurvePeak,
    CurvePoint,
    FittedPoint,
    LactationCurveResponse,
    Projection305,
    WoodParams,
)
from src.interfaces.http.schemas.lactations import (
    LactationResponse,
    LactationsListResponse,
)

router = APIRouter(tags=["lactations"])


@router.get(
    "/animals/{animal_id}/lactations",
    response_model=LactationsListResponse,
)
async def get_animal_lactations(
    animal_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> LactationsListResponse:
    """Get all lactations for an animal with production metrics.

    Returns lactations ordered by number (most recent first) with:
    - Total volume in liters
    - Days in milk
    - Average daily production
    - Production count
    """
    lactations_with_metrics = await list_lactations.execute(
        uow=uow,
        tenant_id=context.tenant_id,
        role=context.role,
        animal_id=animal_id,
    )

    items = []
    for lm in lactations_with_metrics:
        lactation_response = LactationResponse.model_validate(lm.lactation)
        lactation_response.total_volume_l = lm.total_volume_l
        lactation_response.days_in_milk = lm.days_in_milk
        lactation_response.average_daily_l = lm.average_daily_l
        lactation_response.production_count = lm.production_count
        lactation_response.total_amount = lm.total_amount
        lactation_response.currency = lm.currency
        items.append(hide_money(lactation_response, context.role))

    return LactationsListResponse(items=items)


@router.get(
    "/lactations/{lactation_id}",
    response_model=LactationResponse,
)
async def get_lactation(
    lactation_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> LactationResponse:
    """Get details of a specific lactation with metrics."""
    async with uow:
        lactation = await uow.lactations.get(context.tenant_id, lactation_id)
        if not lactation:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail="Lactation not found")

        # Same numbers as the list, from the same place, so the detail of a
        # lactation can never disagree with its card.
        totals = await uow.lactations.metrics_for_lactations(context.tenant_id, [lactation_id])
        metrics = list_lactations.compute_metrics(
            lactation,
            totals.get(lactation_id),
            await list_lactations.default_currency(uow, context.tenant_id),
        )

        response = LactationResponse.model_validate(lactation)
        response.total_volume_l = metrics.total_volume_l
        response.days_in_milk = metrics.days_in_milk
        response.average_daily_l = metrics.average_daily_l
        response.production_count = metrics.production_count
        response.total_amount = metrics.total_amount
        response.currency = metrics.currency

        return hide_money(response, context.role)


@router.get("/lactations/{lactation_id}/curve", response_model=LactationCurveResponse)
async def get_lactation_curve(
    lactation_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> LactationCurveResponse:
    """Daily liters with DIM, peak, totals and the 305-day projection (live).

    See application.services.lactation_curve for the projection methods."""
    from src.application.errors import NotFound
    from src.application.services.lactation_curve import load_curve
    from src.utils.datetime_tz import local_today

    lactation = await uow.lactations.get(context.tenant_id, lactation_id)
    if not lactation:
        raise NotFound("Lactation not found")
    curve = await load_curve(uow, context.tenant_id, lactation, local_today())
    wood = curve.projection.wood
    points = curve.points
    peak = max(points, key=lambda p: p.liters, default=None)
    return LactationCurveResponse(
        lactation_id=str(lactation.id),
        animal_id=str(lactation.animal_id),
        number=lactation.number,
        start_date=lactation.start_date,
        end_date=lactation.end_date,
        status=lactation.status,
        current_dim=curve.current_dim,
        recorded_days=len(points),
        total_liters=curve.total_liters,
        sellable_liters=round(curve.total_liters - curve.discarded_liters, 2),
        discarded_liters=curve.discarded_liters,
        average_daily_liters=round(curve.total_liters / len(points), 2) if points else None,
        peak=CurvePeak(date=peak.day, dim=peak.dim, liters=peak.liters) if peak else None,
        projection_305=Projection305(
            liters=curve.projection.liters_305,
            method=curve.projection.method,
            confidence=curve.projection.confidence,
            wood=WoodParams(
                a=round(wood.a, 4),
                b=round(wood.b, 4),
                c=round(wood.c, 5),
                r2=round(wood.r2, 3),
                peak_dim=wood.peak_dim,
            )
            if wood
            else None,
        ),
        points=[
            CurvePoint(
                date=p.day,
                dim=p.dim,
                liters=p.liters,
                sellable_liters=round(p.sellable, 2),
                discarded_liters=p.discarded,
                fitted_liters=round(wood.predict(p.dim), 2) if wood else None,
            )
            for p in points
        ],
        fitted_curve=[FittedPoint(dim=t, liters=v) for t, v in curve.fitted],
    )
