from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.application.errors import PermissionDenied
from src.application.use_cases.reproduction import (
    create_sire,
    delete_sire,
    herd_sires,
    list_sires,
    sire_performance_report,
    sire_performance_summary,
    update_sire,
)
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.sire_catalog import (
    HerdBullCandidate,
    ImportFromHerdRequest,
    SireCatalogCreate,
    SireCatalogListResponse,
    SireCatalogResponse,
    SireCatalogUpdate,
    SirePerformanceResponse,
    SirePerformanceSummaryResponse,
)
from src.interfaces.middleware.auth_middleware import AuthContext

router = APIRouter(prefix="/reproduction/sires", tags=["reproduction"])


@router.post("", response_model=SireCatalogResponse, status_code=status.HTTP_201_CREATED)
async def create_sire_endpoint(
    payload: SireCatalogCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Add a sire to the catalog (ADMIN, MANAGER)."""
    if not context.role.can_manage_sires():
        raise PermissionDenied("Role not allowed to manage sires or semen stock")
    input_data = create_sire.CreateSireInput(
        name=payload.name,
        short_code=payload.short_code,
        registry_code=payload.registry_code,
        registry_name=payload.registry_name,
        breed_id=payload.breed_id,
        animal_id=payload.animal_id,
        genetic_notes=payload.genetic_notes,
        data=payload.data,
    )
    result = await create_sire.execute(uow, context.tenant_id, input_data)
    await uow.commit()
    return result


@router.get("", response_model=SireCatalogListResponse)
async def list_sires_endpoint(
    active_only: bool = True,
    search: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Sires of the catalog."""
    result = await list_sires.execute(
        uow,
        context.tenant_id,
        active_only=active_only,
        search=search,
        limit=limit,
        offset=offset,
    )
    return {
        "items": result.items,
        "total": result.total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/performance-summary", response_model=SirePerformanceSummaryResponse)
async def sire_performance_summary_endpoint(
    date_from: date = Query(...),
    date_to: date = Query(...),
    include_inactive: bool = Query(default=False),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Results of every sire in a range."""
    dt_from = datetime.combine(date_from, datetime.min.time(), tzinfo=UTC)
    dt_to = datetime.combine(date_to, datetime.max.time().replace(microsecond=0), tzinfo=UTC)
    items = await sire_performance_summary.execute(
        uow,
        context.tenant_id,
        date_from=dt_from,
        date_to=dt_to,
        include_inactive=include_inactive,
    )
    return {
        "items": [
            {
                "sire": item.sire,
                "total_inseminations": item.total_inseminations,
                "confirmed_pregnancies": item.confirmed_pregnancies,
                "conception_rate": item.conception_rate,
                "straws_used": item.straws_used,
                "straws_in_stock": item.straws_in_stock,
            }
            for item in items
        ],
        "date_from": dt_from,
        "date_to": dt_to,
        "include_inactive": include_inactive,
    }


@router.get("/herd-candidates", response_model=list[HerdBullCandidate])
async def list_herd_candidates_endpoint(
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Males of the herd that can be imported into the catalog."""
    return await herd_sires.list_herd_candidates(uow, context.tenant_id)


@router.post(
    "/import-from-herd",
    response_model=list[SireCatalogResponse],
    status_code=status.HTTP_201_CREATED,
)
async def import_from_herd_endpoint(
    payload: ImportFromHerdRequest,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Add herd bulls to the catalog, named after the animal and linked to it."""
    if not context.role.can_manage_sires():
        raise PermissionDenied("Role not allowed to manage sires or semen stock")
    created = await herd_sires.import_from_herd(uow, context.tenant_id, payload.animal_ids)
    await uow.commit()
    return created


@router.get("/{sire_id}", response_model=SireCatalogResponse)
async def get_sire_endpoint(
    sire_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """One sire."""
    sire = await uow.sire_catalog.get(context.tenant_id, sire_id)
    if not sire:
        raise HTTPException(status_code=404, detail="Sire not found")
    return sire


@router.put("/{sire_id}", response_model=SireCatalogResponse)
async def update_sire_endpoint(
    sire_id: UUID,
    payload: SireCatalogUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a sire (ADMIN, MANAGER)."""
    if not context.role.can_manage_sires():
        raise PermissionDenied("Role not allowed to manage sires or semen stock")
    input_data = update_sire.UpdateSireInput(
        sire_id=sire_id,
        **payload.model_dump(exclude_unset=True),
        fields_set=frozenset(payload.model_fields_set),
    )
    result = await update_sire.execute(uow, context.tenant_id, input_data)
    await uow.commit()
    return result


@router.delete("/{sire_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_sire_endpoint(
    sire_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Delete a sire (ADMIN)."""
    if not context.role.can_delete():
        raise PermissionDenied("Only admins can delete sires or semen stock")
    await delete_sire.execute(uow, context.tenant_id, sire_id)
    await uow.commit()


@router.get("/{sire_id}/performance", response_model=SirePerformanceResponse)
async def sire_performance_endpoint(
    sire_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Results of one sire."""
    result = await sire_performance_report.execute(uow, context.tenant_id, sire_id)
    return {
        "sire": result.sire,
        "total_inseminations": result.total_inseminations,
        "confirmed_pregnancies": result.confirmed_pregnancies,
        "conception_rate": result.conception_rate,
    }
