from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.application.patching import resolve_patch
from src.domain.models.lot import Lot
from src.infrastructure.auth.context import AuthContext
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.lots import LotCreate, LotResponse, LotUpdate

router = APIRouter(prefix="/lots", tags=["lots"])


@router.get("/", response_model=list[LotResponse])
async def list_lots(
    *,
    uow: SQLAlchemyUnitOfWork = Depends(get_uow),
    context: AuthContext = Depends(get_auth_context),
    active: bool | None = Query(None),
):
    """Lots of the farm."""
    lots = await uow.lots.list_for_tenant(context.tenant_id, active=active)
    return [LotResponse(id=str(x.id), name=x.name, active=x.active, notes=x.notes) for x in lots]


@router.post("/", response_model=LotResponse, status_code=status.HTTP_201_CREATED)
async def create_lot(
    payload: LotCreate,
    *,
    uow: SQLAlchemyUnitOfWork = Depends(get_uow),
    context: AuthContext = Depends(get_auth_context),
):
    """Create a lot (ADMIN, MANAGER)."""
    if not context.role.can_manage_catalogs():
        from src.application.errors import PermissionDenied

        raise PermissionDenied("Role not allowed to create lots")
    # Enforce unique name per tenant (case-insensitive)
    existing = await uow.lots.find_by_name(context.tenant_id, payload.name.strip())
    if existing:
        from src.application.errors import ConflictError

        raise ConflictError("Lot name already exists for tenant")
    lot = Lot.create(
        tenant_id=context.tenant_id,
        name=payload.name.strip(),
        active=payload.active,
        notes=payload.notes,
    )
    created = await uow.lots.add(lot)
    await uow.commit()
    return LotResponse(
        id=str(created.id), name=created.name, active=created.active, notes=created.notes
    )


@router.put("/{lot_id}", response_model=LotResponse)
async def update_lot(
    lot_id: UUID,
    payload: LotUpdate,
    *,
    uow: SQLAlchemyUnitOfWork = Depends(get_uow),
    context: AuthContext = Depends(get_auth_context),
):
    """Edit a lot (ADMIN, MANAGER)."""
    if not context.role.can_manage_catalogs():
        from src.application.errors import PermissionDenied

        raise PermissionDenied("Role not allowed to update lots")
    # `notes` is nullable, so sending it as null is how it gets erased; `name`
    # and `active` are NOT NULL and a null there is ignored rather than fatal.
    updates = resolve_patch(
        payload,
        ("name", "active", "notes"),
        sent=payload.model_fields_set,
        nullable={"notes"},
    )
    if isinstance(updates.get("name"), str):
        updates["name"] = updates["name"].strip()
    updated = await uow.lots.update(context.tenant_id, lot_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Lot not found")

    # Same as breeds: `animals.lot` holds the name as text next to
    # `current_lot_id` for the herd list's search and sort, so a rename has to
    # reach the animals or they keep showing the lot's old name.
    if "name" in updates:
        await uow.animals.rename_catalog_reference(
            context.tenant_id, lot_id=lot_id, new_name=updated.name
        )

    await uow.commit()
    return LotResponse(
        id=str(updated.id), name=updated.name, active=updated.active, notes=updated.notes
    )


@router.delete("/{lot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_lot(
    lot_id: UUID,
    *,
    uow: SQLAlchemyUnitOfWork = Depends(get_uow),
    context: AuthContext = Depends(get_auth_context),
):
    """Delete a lot (ADMIN, MANAGER). 409 if it still has animals."""
    if not context.role.can_manage_catalogs():
        from src.application.errors import PermissionDenied

        raise PermissionDenied("Role not allowed to delete lots")
    # Prevent delete if animals assigned (by id or by legacy name)
    existing = await uow.lots.get(context.tenant_id, lot_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Lot not found")
    refs = await uow.animals.count_by_current_lot_id_or_name(
        context.tenant_id, lot_id=lot_id, lot_name=existing.name
    )
    if refs > 0:
        raise HTTPException(status_code=409, detail="Lot has animals assigned; deactivate instead")
    ok = await uow.lots.soft_delete(context.tenant_id, lot_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Lot not found")
    await uow.commit()
    return None
