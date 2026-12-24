from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.application.errors import PermissionDenied
from src.application.use_cases.reproduction import (
    add_semen_stock,
    list_semen_stock,
    update_semen_stock,
)
from src.domain.value_objects.role import Role
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.money import hide_money
from src.interfaces.http.schemas.semen_inventory import (
    SemenInventoryAutocompleteResponse,
    SemenInventoryCreate,
    SemenInventoryListResponse,
    SemenInventoryResponse,
    SemenInventoryUpdate,
)
from src.interfaces.middleware.auth_middleware import AuthContext

router = APIRouter(prefix="/reproduction/semen", tags=["reproduction"])


@router.post("", response_model=SemenInventoryResponse, status_code=status.HTTP_201_CREATED)
async def add_semen_stock_endpoint(
    payload: SemenInventoryCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Add a batch of straws (ADMIN, MANAGER). The cost is ignored unless ADMIN sends it."""
    if not context.role.can_manage_sires():
        raise PermissionDenied("Role not allowed to manage sires or semen stock")
    input_data = add_semen_stock.AddSemenStockInput(
        sire_catalog_id=payload.sire_catalog_id,
        initial_quantity=payload.initial_quantity,
        batch_code=payload.batch_code,
        tank_id=payload.tank_id,
        canister_position=payload.canister_position,
        supplier=payload.supplier,
        cost_per_straw=payload.cost_per_straw if context.role.can_see_money() else None,
        currency=payload.currency,
        purchase_date=payload.purchase_date,
        expiry_date=payload.expiry_date,
        notes=payload.notes,
    )
    result = await add_semen_stock.execute(uow, context.tenant_id, input_data)
    await uow.commit()
    return hide_money(SemenInventoryResponse.model_validate(result), context.role)


@router.get("", response_model=SemenInventoryListResponse)
async def list_semen_stock_endpoint(
    sire_catalog_id: UUID | None = None,
    in_stock_only: bool = False,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Semen batches with their bull. `cost_per_straw` is null except for ADMIN."""
    result = await list_semen_stock.execute(
        uow,
        context.tenant_id,
        sire_catalog_id=sire_catalog_id,
        in_stock_only=in_stock_only,
        limit=limit,
        offset=offset,
    )
    breeds_count = await uow.semen_inventory.count_distinct_breeds(
        context.tenant_id, in_stock_only=True
    )
    return {
        "items": await _with_sire(uow, context.tenant_id, result.items, context.role),
        "total": result.total,
        "limit": limit,
        "offset": offset,
        "breeds_count": breeds_count,
    }


@router.get("/autocomplete", response_model=SemenInventoryAutocompleteResponse)
async def autocomplete_values_endpoint(
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Suppliers, batches, tanks and canisters already used, to suggest in the form."""
    return await uow.semen_inventory.get_autocomplete_values(context.tenant_id)


@router.get("/{stock_id}", response_model=SemenInventoryResponse)
async def get_semen_stock_endpoint(
    stock_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """One semen batch. `cost_per_straw` is null except for ADMIN."""
    stock = await uow.semen_inventory.get(context.tenant_id, stock_id)
    if not stock:
        raise HTTPException(status_code=404, detail="Semen stock not found")
    items = await _with_sire(uow, context.tenant_id, [stock], context.role)
    return items[0]


@router.put("/{stock_id}", response_model=SemenInventoryResponse)
async def update_semen_stock_endpoint(
    stock_id: UUID,
    payload: SemenInventoryUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a batch (ADMIN, MANAGER). The cost only changes when ADMIN sends it."""
    if not context.role.can_manage_sires():
        raise PermissionDenied("Role not allowed to manage sires or semen stock")
    changes = payload.model_dump(exclude_unset=True)
    if not context.role.can_see_money():
        # The form of a role that cannot see the cost must not erase it.
        changes.pop("cost_per_straw", None)
        changes.pop("currency", None)
    input_data = update_semen_stock.UpdateSemenStockInput(
        stock_id=stock_id, **changes, fields_set=frozenset(changes)
    )
    result = await update_semen_stock.execute(uow, context.tenant_id, input_data)
    await uow.commit()
    return hide_money(SemenInventoryResponse.model_validate(result), context.role)


@router.delete("/{stock_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_semen_stock_endpoint(
    stock_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Delete a batch (ADMIN)."""
    if not context.role.can_delete():
        raise PermissionDenied("Only admins can delete sires or semen stock")
    await update_semen_stock.delete(uow, context.tenant_id, stock_id)
    await uow.commit()


async def _with_sire(
    uow, tenant_id: UUID, stocks: list, role: Role
) -> list[SemenInventoryResponse]:
    """Attach the bull's name and code to each stock row.

    The whole catalog is fetched once (a tenant has a handful of bulls) instead
    of one lookup per row.
    """
    if not stocks:
        return []
    sires = {s.id: s for s in await uow.sire_catalog.list(tenant_id, active_only=False, limit=None)}
    items: list[SemenInventoryResponse] = []
    for stock in stocks:
        item = SemenInventoryResponse.model_validate(stock)
        sire = sires.get(stock.sire_catalog_id)
        if sire:
            item.sire_name = sire.name
            item.sire_code = sire.short_code or sire.registry_code
        items.append(hide_money(item, role))
    return items
