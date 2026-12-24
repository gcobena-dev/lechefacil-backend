from __future__ import annotations

from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.application.errors import PermissionDenied
from src.application.use_cases.health import (
    bulk_create_health_records,
    create_health_record,
    delete_health_record,
    list_health_records,
    update_health_record,
)
from src.domain.models.health_record import is_in_withdrawal
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.money import hide_health_cost
from src.interfaces.http.schemas.health_records import (
    HealthEventTypeLiteral,
    HealthRecordAnimal,
    HealthRecordBulkCreate,
    HealthRecordBulkResponse,
    HealthRecordCreate,
    HealthRecordListResponse,
    HealthRecordResponse,
    HealthRecordUpdate,
    HerdHealthRecordListResponse,
    HerdHealthRecordResponse,
)
from src.interfaces.middleware.auth_middleware import AuthContext
from src.utils.datetime_tz import local_today

router = APIRouter(prefix="/animals/{animal_id}/health", tags=["health"])
herd_router = APIRouter(prefix="/health-records", tags=["health"])


@herd_router.get("", response_model=HerdHealthRecordListResponse)
async def list_herd_health_records_endpoint(
    date_from: date | None = Query(None, description="Event day (Ecuador), inclusive"),
    date_to: date | None = Query(None, description="Event day (Ecuador), inclusive"),
    event_type: HealthEventTypeLiteral | None = Query(None),
    animal_id: UUID | None = Query(None),
    in_withdrawal: bool = Query(False, description="Only records in milk withdrawal today"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    format: Literal["json", "xlsx"] = Query(
        "json", description="xlsx: every record of the filters (no paging), as Excel"
    ),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Health records of the whole herd (newest first), with their animal."""
    today = local_today()
    if format == "xlsx":
        limit, offset = 100_000, 0
    records, total = await uow.health_records.list_for_tenant(
        context.tenant_id,
        date_from=date_from,
        date_to=date_to,
        event_type=event_type,
        animal_id=animal_id,
        in_withdrawal_on=today if in_withdrawal else None,
        limit=limit,
        offset=offset,
    )
    # One query for every animal of the page (not one per animal).
    animals: dict[UUID, HealthRecordAnimal] = {
        aid: HealthRecordAnimal(id=a.id, tag=a.tag, name=a.name)
        for aid, a in (
            await uow.animals.get_many(context.tenant_id, {r.animal_id for r in records})
        ).items()
    }
    items = [
        hide_health_cost(
            HerdHealthRecordResponse.model_validate(
                {
                    **HealthRecordResponse.model_validate(r).model_dump(),
                    "animal": animals.get(r.animal_id),
                    "in_withdrawal": is_in_withdrawal(today, r.occurred_at, r.withdrawal_until),
                }
            ),
            context.role,
        )
        for r in records
    ]
    if format == "xlsx":
        from src.infrastructure.export.xlsx import xlsx_response
        from src.interfaces.http.exports import health_records_sheet

        name = f"salud_{date_from or 'inicio'}_{date_to or today}"
        return xlsx_response(name, [health_records_sheet(items)])
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@herd_router.post(
    "/bulk", response_model=HealthRecordBulkResponse, status_code=status.HTTP_201_CREATED
)
async def bulk_create_health_records_endpoint(
    payload: HealthRecordBulkCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """The same health event for `animal_ids` and/or the active animals of `lot_id`."""
    if not context.role.can_write_health():
        raise PermissionDenied("Role not allowed to create health records")
    event = create_health_record.CreateHealthRecordInput(
        animal_id=None,  # type: ignore[arg-type]  (one per animal below)
        event_type=payload.event_type,
        occurred_at=payload.occurred_at,
        veterinarian=payload.veterinarian,
        cost=payload.cost,
        notes=payload.notes,
        vaccine_name=payload.vaccine_name,
        next_dose_date=payload.next_dose_date,
        medication=payload.medication,
        duration_days=payload.duration_days,
        withdrawal_days=payload.withdrawal_days,
        meat_withdrawal_days=payload.meat_withdrawal_days,
        recorded_by=context.user_id,
        protocol_id=payload.protocol_id,
    )
    records = await bulk_create_health_records.execute(
        uow,
        context.tenant_id,
        bulk_create_health_records.BulkHealthRecordsInput(
            event=event, animal_ids=payload.animal_ids, lot_id=payload.lot_id
        ),
    )
    await uow.commit()
    return {"created": len(records), "items": records}


@router.post("", response_model=HealthRecordResponse, status_code=status.HTTP_201_CREATED)
async def create_health_record_endpoint(
    animal_id: UUID,
    payload: HealthRecordCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Create a new health record for an animal."""
    if not context.role.can_write_health():
        raise PermissionDenied("Role not allowed to create health records")

    input_data = create_health_record.CreateHealthRecordInput(
        animal_id=animal_id,
        event_type=payload.event_type,
        occurred_at=payload.occurred_at,
        veterinarian=payload.veterinarian,
        cost=payload.cost,
        notes=payload.notes,
        vaccine_name=payload.vaccine_name,
        next_dose_date=payload.next_dose_date,
        medication=payload.medication,
        duration_days=payload.duration_days,
        withdrawal_days=payload.withdrawal_days,
        meat_withdrawal_days=payload.meat_withdrawal_days,
        recorded_by=context.user_id,
        protocol_id=payload.protocol_id,
    )

    result = await create_health_record.execute(uow, context.tenant_id, input_data)
    await uow.commit()

    return result.health_record


@router.get("", response_model=HealthRecordListResponse)
async def list_health_records_endpoint(
    animal_id: UUID,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """List health records for an animal."""

    result = await list_health_records.execute(uow, context.tenant_id, animal_id, limit, offset)

    return {
        "items": [
            hide_health_cost(HealthRecordResponse.model_validate(r), context.role)
            for r in result.items
        ],
        "total": result.total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{record_id}", response_model=HealthRecordResponse)
async def get_health_record_endpoint(
    animal_id: UUID,
    record_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Get a specific health record."""

    record = await uow.health_records.get(context.tenant_id, record_id)
    if not record or record.animal_id != animal_id:
        raise HTTPException(status_code=404, detail="Health record not found")

    return hide_health_cost(HealthRecordResponse.model_validate(record), context.role)


@router.put("/{record_id}", response_model=HealthRecordResponse)
async def update_health_record_endpoint(
    animal_id: UUID,
    record_id: UUID,
    payload: HealthRecordUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Update a health record."""
    if not context.role.can_write_health():
        raise PermissionDenied("Role not allowed to update health records")

    input_data = update_health_record.UpdateHealthRecordInput(
        record_id=record_id,
        animal_id=animal_id,
        **payload.model_dump(exclude_unset=True),
        fields_set=frozenset(payload.model_fields_set),
    )

    record = await update_health_record.execute(uow, context.tenant_id, input_data)
    await uow.commit()

    return record


@router.delete("/{record_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_health_record_endpoint(
    animal_id: UUID,
    record_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Delete a health record."""
    if not context.role.can_delete_health():
        raise PermissionDenied("Role not allowed to delete health records")

    await delete_health_record.execute(uow, context.tenant_id, record_id, animal_id)
    await uow.commit()
