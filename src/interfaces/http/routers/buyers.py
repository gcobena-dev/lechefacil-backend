from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from src.application.errors import NotFound, PermissionDenied, ValidationError
from src.domain.models.buyer import Buyer
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.money import hide_money
from src.interfaces.http.schemas.buyers import BuyerCreate, BuyerResponse, BuyerUpdate

router = APIRouter(prefix="/buyers", tags=["buyers"])


@router.get("/", response_model=list[BuyerResponse])
async def list_buyers(
    active_only: bool | None = Query(
        None, description="Only active buyers (for pickers). By default all are listed."
    ),
    include_inactive: bool | None = Query(
        None, description="Deprecated alias: include_inactive=false is active_only=true"
    ),
    role: str | None = Query(
        None, description="Only contacts with this role: MILK, LIVESTOCK or SUPPLIER"
    ),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """All buyers by default, inactive ones included: the deployed apps call this
    without parameters and need their names for the history."""
    if active_only is None:
        active_only = include_inactive is False
    items = await uow.buyers.list(context.tenant_id, include_inactive=not active_only, role=role)
    return [hide_money(BuyerResponse.model_validate(item), context.role) for item in items]


@router.post("/", response_model=BuyerResponse, status_code=status.HTTP_201_CREATED)
async def create_buyer(
    payload: BuyerCreate, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Create a buyer or supplier (ADMIN)."""
    if not context.role.can_manage_prices():
        raise PermissionDenied("Role not allowed to create buyers")
    buyer = Buyer.create(
        tenant_id=context.tenant_id,
        name=payload.name,
        code=payload.code,
        contact=payload.contact,
        is_active=payload.is_active,
        quality_rules=payload.quality_rules.model_dump(mode="json")
        if payload.quality_rules
        else None,
        roles=list(dict.fromkeys(payload.roles)),
    )
    created = await uow.buyers.add(buyer)
    await uow.commit()
    return BuyerResponse.model_validate(created)


@router.put("/{buyer_id}", response_model=BuyerResponse)
async def update_buyer(
    buyer_id: UUID,
    payload: BuyerUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a buyer. `{"is_active": false}` deactivates it (it is never deleted:
    its deliveries and prices keep pointing at it)."""
    if not context.role.can_manage_prices():
        raise PermissionDenied("Role not allowed to update buyers")
    # name and is_active are NOT NULL: a null there is ignored, not stored.
    data = {
        k: v
        for k, v in payload.model_dump(exclude_unset=True).items()
        if v is not None or k in {"code", "contact", "quality_rules"}
    }
    if data.get("is_active") is False:
        # Deliveries and productions sent without buyer_id use the farm's default
        # buyer: deactivating it would make all of them fail.
        cfg = await uow.tenant_config.get(context.tenant_id)
        if cfg is not None and cfg.default_buyer_id == buyer_id:
            raise ValidationError(
                "No se puede desactivar el comprador predeterminado de la finca. "
                "Primero registre un precio con otro comprador para cambiar el predeterminado.",
                details={"reason": "default_buyer"},
            )
    if "roles" in data:
        data["roles"] = list(dict.fromkeys(data["roles"]))
        if "MILK" not in data["roles"]:
            cfg = await uow.tenant_config.get(context.tenant_id)
            if cfg is not None and cfg.default_buyer_id == buyer_id:
                raise ValidationError(
                    "El comprador predeterminado de la leche no puede dejar de comprar leche.",
                    details={"reason": "default_buyer"},
                )
    if "quality_rules" in data and payload.quality_rules is not None:
        data["quality_rules"] = payload.quality_rules.model_dump(mode="json")
    if not data:
        buyer = await uow.buyers.get(context.tenant_id, buyer_id)
        if not buyer:
            raise NotFound("Buyer not found")
        return BuyerResponse.model_validate(buyer)
    updated = await uow.buyers.update(context.tenant_id, buyer_id, data)
    if not updated:
        raise NotFound("Buyer not found")
    await uow.commit()
    return BuyerResponse.model_validate(updated)
