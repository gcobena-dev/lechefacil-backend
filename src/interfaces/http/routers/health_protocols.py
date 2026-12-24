from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from src.application.errors import NotFound, PermissionDenied, ValidationError
from src.application.services.health_protocols import load_protocols_due
from src.domain.models.health_protocol import HealthProtocol
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.health_protocols import (
    HealthProtocolCreate,
    HealthProtocolResponse,
    HealthProtocolUpdate,
    ProtocolDueAnimal,
    ProtocolDueItem,
    ProtocolDueResponse,
)
from src.interfaces.middleware.auth_middleware import AuthContext
from src.utils.datetime_tz import local_today

router = APIRouter(prefix="/health-protocols", tags=["health"])


async def _check_lot(uow, tenant_id: UUID, lot_id: UUID | None) -> None:
    if lot_id is not None and not await uow.lots.get(tenant_id, lot_id):
        raise ValidationError("Invalid lot_id", details={"lot_id": str(lot_id)})


@router.get("", response_model=list[HealthProtocolResponse])
async def list_protocols(
    include_inactive: bool = Query(False),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Vaccine and treatment protocols of the farm."""
    return await uow.health_protocols.list(
        context.tenant_id, active=None if include_inactive else True
    )


@router.get("/due", response_model=ProtocolDueResponse)
async def protocols_due(
    date_param: date | None = Query(None, alias="date"),
    within_days: int = Query(0, ge=0, le=365),
    protocol_id: UUID | None = Query(None),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Applications due by `date + within_days`, computed live (overdue included)."""
    on_date = date_param or local_today()
    due = await load_protocols_due(
        uow, context.tenant_id, on_date, within_days=within_days, protocol_id=protocol_id
    )
    items = [
        ProtocolDueItem(
            protocol_id=d.protocol.id,
            protocol_name=d.protocol.name,
            event_type=d.protocol.event_type,
            product=d.protocol.product,
            animal=ProtocolDueAnimal(id=d.animal.id, tag=d.animal.tag, name=d.animal.name),
            due_date=d.due_date,
            days_until=d.days_until(on_date),
            last_applied_on=d.last_applied_on,
            first_time=d.first_time,
            status=d.status,
        )
        for d in due
    ]
    return ProtocolDueResponse(date=on_date, within_days=within_days, total=len(items), items=items)


@router.post("", response_model=HealthProtocolResponse, status_code=status.HTTP_201_CREATED)
async def create_protocol(
    payload: HealthProtocolCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Create a protocol (ADMIN, MANAGER, VETERINARIAN)."""
    if not context.role.can_write_health():
        raise PermissionDenied("Role not allowed to manage health protocols")
    await _check_lot(uow, context.tenant_id, payload.lot_id)
    created = await uow.health_protocols.add(
        HealthProtocol.create(context.tenant_id, **payload.model_dump())
    )
    await uow.commit()
    return created


@router.get("/{protocol_id}", response_model=HealthProtocolResponse)
async def get_protocol(
    protocol_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """One protocol."""
    protocol = await uow.health_protocols.get(context.tenant_id, protocol_id)
    if not protocol:
        raise NotFound("Health protocol not found")
    return protocol


@router.put("/{protocol_id}", response_model=HealthProtocolResponse)
async def update_protocol(
    protocol_id: UUID,
    payload: HealthProtocolUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a protocol (ADMIN, MANAGER, VETERINARIAN)."""
    if not context.role.can_write_health():
        raise PermissionDenied("Role not allowed to manage health protocols")
    protocol = await uow.health_protocols.get(context.tenant_id, protocol_id)
    if not protocol:
        raise NotFound("Health protocol not found")
    for name, value in payload.model_dump(exclude_unset=True).items():
        if value is None and name in ("name", "event_type", "interval_days", "scope", "active"):
            continue
        setattr(protocol, name, value)
    if protocol.scope == "LOT" and protocol.lot_id is None:
        raise ValidationError("lot_id is required when scope is LOT")
    await _check_lot(uow, context.tenant_id, protocol.lot_id)
    protocol.bump_version()
    updated = await uow.health_protocols.update(protocol)
    await uow.commit()
    return updated


@router.delete("/{protocol_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_protocol(
    protocol_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Soft delete. Records that applied it keep their protocol_id."""
    if not context.role.can_delete_health():
        raise PermissionDenied("Role not allowed to delete health protocols")
    protocol = await uow.health_protocols.get(context.tenant_id, protocol_id)
    if not protocol:
        raise NotFound("Health protocol not found")
    protocol.deleted_at = datetime.now(UTC)
    protocol.bump_version()
    await uow.health_protocols.update(protocol)
    await uow.commit()
