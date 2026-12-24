"""Farm costs CRUD (ADMIN)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from src.application.errors import NotFound, PermissionDenied, ValidationError
from src.domain.models.farm_cost import COST_CATEGORIES, FarmCost
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.farm_costs import (
    FarmCostCreate,
    FarmCostListResponse,
    FarmCostResponse,
    FarmCostUpdate,
)

router = APIRouter(prefix="/farm-costs", tags=["costs"])


def _check(context: AuthContext) -> None:
    if not context.role.can_manage_costs():
        raise PermissionDenied("Role not allowed to manage farm costs")


async def _lot_names(uow, tenant_id) -> dict[UUID, str]:
    return {lot.id: lot.name for lot in await uow.lots.list_for_tenant(tenant_id)}


async def _check_lot(uow, tenant_id, lot_id: UUID | None) -> None:
    if lot_id is not None and not await uow.lots.get(tenant_id, lot_id):
        raise NotFound("Lot not found")


def to_response(cost: FarmCost, lots: dict[UUID, str]) -> FarmCostResponse:
    return FarmCostResponse(
        id=cost.id,
        date=cost.date,
        category=cost.category,
        amount=cost.amount,
        lot_id=cost.lot_id,
        lot_name=lots.get(cost.lot_id) if cost.lot_id else None,
        description=cost.description,
        recorded_by=cost.recorded_by,
        created_at=cost.created_at,
        updated_at=cost.updated_at,
        version=cost.version,
    )


def parse_categories(category: str | None) -> list[str] | None:
    if not category:
        return None
    cats = [c.strip().upper() for c in category.split(",") if c.strip()]
    bad = [c for c in cats if c not in COST_CATEGORIES]
    if bad:
        raise ValidationError(f"Unknown category: {', '.join(bad)}")
    return cats


@router.get("", response_model=FarmCostListResponse)
async def list_farm_costs(
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    category: str | None = Query(None, description="CSV of ALIMENTO,VETERINARIO,..."),
    lot_id: UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Farm costs, newest first, with their total (ADMIN)."""
    _check(context)
    items, total, amount = await uow.farm_costs.list(
        context.tenant_id,
        date_from=date_from,
        date_to=date_to,
        categories=parse_categories(category),
        lot_id=lot_id,
        limit=limit,
        offset=offset,
    )
    lots = await _lot_names(uow, context.tenant_id)
    return FarmCostListResponse(
        items=[to_response(c, lots) for c in items],
        total=total,
        total_amount=Decimal(str(amount)).quantize(Decimal("0.01")),
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=FarmCostResponse, status_code=status.HTTP_201_CREATED)
async def create_farm_cost(
    payload: FarmCostCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Record a cost (ADMIN)."""
    _check(context)
    await _check_lot(uow, context.tenant_id, payload.lot_id)
    cost = FarmCost.create(
        context.tenant_id,
        payload.date,
        payload.category,
        payload.amount.quantize(Decimal("0.01")),
        lot_id=payload.lot_id,
        description=payload.description,
        recorded_by=context.user_id,
    )
    created = await uow.farm_costs.add(cost)
    await uow.commit()
    return to_response(created, await _lot_names(uow, context.tenant_id))


@router.get("/{cost_id}", response_model=FarmCostResponse)
async def get_farm_cost(
    cost_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """One cost (ADMIN)."""
    _check(context)
    cost = await uow.farm_costs.get(context.tenant_id, cost_id)
    if not cost:
        raise NotFound("Farm cost not found")
    return to_response(cost, await _lot_names(uow, context.tenant_id))


@router.put("/{cost_id}", response_model=FarmCostResponse)
async def update_farm_cost(
    cost_id: UUID,
    payload: FarmCostUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a cost (ADMIN)."""
    _check(context)
    cost = await uow.farm_costs.get(context.tenant_id, cost_id)
    if not cost:
        raise NotFound("Farm cost not found")
    sent = payload.model_fields_set
    for f in ("date", "category", "amount"):
        if f in sent and getattr(payload, f) is not None:
            setattr(cost, f, getattr(payload, f))
    if "lot_id" in sent:
        await _check_lot(uow, context.tenant_id, payload.lot_id)
        cost.lot_id = payload.lot_id
    if "description" in sent:
        cost.description = payload.description
    cost.bump_version()
    updated = await uow.farm_costs.update(cost)
    await uow.commit()
    return to_response(updated, await _lot_names(uow, context.tenant_id))


@router.delete("/{cost_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_farm_cost(
    cost_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Delete a cost (ADMIN)."""
    _check(context)
    cost = await uow.farm_costs.get(context.tenant_id, cost_id)
    if not cost:
        raise NotFound("Farm cost not found")
    cost.deleted_at = datetime.now(UTC)
    cost.bump_version()
    await uow.farm_costs.update(cost)
    await uow.commit()
