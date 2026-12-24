from __future__ import annotations

from fastapi import APIRouter, Depends

from src.application.errors import PermissionDenied, ValidationError
from src.domain.models.tenant_config import TenantConfig
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.money import hide_money
from src.interfaces.http.schemas.tenant_settings import (
    TenantBillingResponse,
    TenantBillingSettings,
    TenantIdentityResponse,
    TenantIdentityUpdate,
)
from src.interfaces.http.schemas.weights import (
    BreedingSettings,
    BreedingSettingsUpdate,
    FarmProfileOut,
    FarmProfileUpdate,
)

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/billing", response_model=TenantBillingResponse)
async def get_billing_settings(
    context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Milk units, default buyer and default price (`default_price_per_l` only for ADMIN)."""
    cfg = await uow.tenant_config.get(context.tenant_id)
    if not cfg:
        cfg = TenantConfig(tenant_id=context.tenant_id)
        cfg = await uow.tenant_config.upsert(cfg)
        await uow.commit()
    return hide_money(TenantBillingResponse.model_validate(cfg), context.role)


@router.put("/billing", response_model=TenantBillingResponse)
async def update_billing_settings(
    payload: TenantBillingSettings,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit the milk defaults (ADMIN)."""
    if not context.role.can_manage_users():
        raise PermissionDenied("Only admin can update billing settings")
    updates = payload.model_dump(exclude_unset=True)
    updated = await uow.tenant_config.update(context.tenant_id, updates)
    if not updated:
        cfg = TenantConfig(tenant_id=context.tenant_id, **updates)
        updated = await uow.tenant_config.upsert(cfg)
    await uow.commit()
    return TenantBillingResponse.model_validate(updated)


@router.get("/tenant", response_model=TenantIdentityResponse)
async def get_tenant_identity(
    context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """The farm's name and location."""
    cfg = await uow.tenant_config.get(context.tenant_id)
    if not cfg:
        cfg = TenantConfig(tenant_id=context.tenant_id)
        cfg = await uow.tenant_config.upsert(cfg)
        await uow.commit()
    return TenantIdentityResponse.model_validate(cfg)


@router.patch("/tenant", response_model=TenantIdentityResponse)
async def update_tenant_identity(
    payload: TenantIdentityUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit the farm's name and location (ADMIN)."""
    if not context.role.can_manage_users():
        raise PermissionDenied("Only admin can update tenant identity")
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        cfg = await uow.tenant_config.get(context.tenant_id)
        if not cfg:
            cfg = TenantConfig(tenant_id=context.tenant_id)
            cfg = await uow.tenant_config.upsert(cfg)
            await uow.commit()
        return TenantIdentityResponse.model_validate(cfg)
    updated = await uow.tenant_config.update(context.tenant_id, updates)
    if not updated:
        cfg = TenantConfig(tenant_id=context.tenant_id, **updates)
        updated = await uow.tenant_config.upsert(cfg)
    await uow.commit()
    return TenantIdentityResponse.model_validate(updated)


@router.get("/breeding", response_model=BreedingSettings)
async def get_breeding_settings(
    context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """When a heifer is ready to breed (age and weight), used by /dashboard/today."""
    from src.application.services.weights import breeding_settings

    months, kg = await breeding_settings(uow, context.tenant_id)
    return BreedingSettings(min_breeding_age_months=months, min_breeding_weight_kg=kg)


@router.put("/breeding", response_model=BreedingSettings)
async def update_breeding_settings(
    payload: BreedingSettingsUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit when a heifer is ready to breed (ADMIN)."""
    from src.application.services.weights import breeding_settings

    if not context.role.can_manage_users():
        raise PermissionDenied("Only admin can update breeding settings")
    updates = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    if updates:
        updated = await uow.tenant_config.update(context.tenant_id, updates)
        if not updated:
            await uow.tenant_config.upsert(TenantConfig(tenant_id=context.tenant_id, **updates))
        await uow.commit()
    months, kg = await breeding_settings(uow, context.tenant_id)
    return BreedingSettings(min_breeding_age_months=months, min_breeding_weight_kg=kg)


@router.get("/farm-profile", response_model=FarmProfileOut)
async def get_farm_profile(context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)):
    """What the farm produces (menus follow it) and its growth targets. Any role."""
    from src.application.services.growth import farm_profile

    p = await farm_profile(uow, context.tenant_id)
    return FarmProfileOut(
        milk_enabled=p.milk_enabled,
        beef_enabled=p.beef_enabled,
        target_sale_weight_kg=p.target_sale_weight_kg,
        min_adg_kg_day=p.min_adg_kg_day,
    )


@router.put("/farm-profile", response_model=FarmProfileOut)
async def update_farm_profile(
    payload: FarmProfileUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Turning milk off hides its menus; nothing is deleted. At least one must stay on."""
    from src.application.services.growth import farm_profile

    if not context.role.can_manage_users():
        raise PermissionDenied("Only admin can change what the farm produces")
    sent = payload.model_fields_set
    updates = {k: getattr(payload, k) for k in sent}
    for k in ("milk_enabled", "beef_enabled", "min_adg_kg_day"):
        if k in updates and updates[k] is None:
            del updates[k]
    current = await farm_profile(uow, context.tenant_id)
    milk = updates.get("milk_enabled", current.milk_enabled)
    beef = updates.get("beef_enabled", current.beef_enabled)
    if not milk and not beef:
        raise ValidationError(
            "La finca tiene que producir leche, carne o ambas",
            details={"field": "milk_enabled"},
        )
    if updates:
        updated = await uow.tenant_config.update(context.tenant_id, updates)
        if not updated:
            await uow.tenant_config.upsert(TenantConfig(tenant_id=context.tenant_id, **updates))
        await uow.commit()
    return await get_farm_profile(context, uow)
