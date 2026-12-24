from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status

from src.application.errors import PermissionDenied
from src.application.events.dispatcher import dispatch_events
from src.application.use_cases.reproduction import (
    get_pending_pregnancy_checks,
    list_inseminations,
    record_insemination,
    record_pregnancy_check,
)
from src.domain.models.insemination import GESTATION_DAYS, PregnancyStatus
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.inseminations import (
    InseminationCreate,
    InseminationListResponse,
    InseminationResponse,
    InseminationUpdate,
    PregnancyCheckInput,
)
from src.interfaces.middleware.auth_middleware import AuthContext
from src.utils.datetime_tz import local_date

router = APIRouter(prefix="/reproduction/inseminations", tags=["reproduction"])


@router.post("", response_model=InseminationResponse, status_code=status.HTTP_201_CREATED)
async def create_insemination_endpoint(
    payload: InseminationCreate,
    background_tasks: BackgroundTasks,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Record a service (ADMIN, MANAGER, VETERINARIAN)."""
    if not context.role.can_record_reproduction():
        raise PermissionDenied("Role not allowed to record inseminations")
    input_data = record_insemination.RecordInseminationInput(
        animal_id=payload.animal_id,
        service_date=payload.service_date,
        method=payload.method,
        sire_catalog_id=payload.sire_catalog_id,
        semen_inventory_id=payload.semen_inventory_id,
        technician=payload.technician,
        straw_count=payload.straw_count,
        heat_detected=payload.heat_detected,
        protocol=payload.protocol,
        notes=payload.notes,
    )
    result = await record_insemination.execute(
        uow, context.tenant_id, input_data, actor_user_id=context.user_id
    )
    await uow.commit()

    # Dispatch notifications in background (post-commit)
    events = uow.drain_events()
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory and events:
        background_tasks.add_task(dispatch_events, session_factory, events)

    return result.insemination


@router.get("", response_model=InseminationListResponse)
async def list_inseminations_endpoint(
    animal_id: UUID | None = None,
    sire_catalog_id: UUID | None = None,
    pregnancy_status: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    sort_by: str | None = None,
    sort_dir: str | None = None,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Services, with filters."""
    result = await list_inseminations.execute(
        uow,
        context.tenant_id,
        animal_id=animal_id,
        sire_catalog_id=sire_catalog_id,
        pregnancy_status=pregnancy_status,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    # Enrich with animal tag/name and sire name
    animal_ids = {ins.animal_id for ins in result.items}
    animals_map = {}
    for aid in animal_ids:
        animal = await uow.animals.get(context.tenant_id, aid)
        if animal:
            animals_map[aid] = animal

    sire_ids = {ins.sire_catalog_id for ins in result.items if ins.sire_catalog_id}
    sires_map = {}
    for sid in sire_ids:
        sire = await uow.sire_catalog.get(context.tenant_id, sid)
        if sire:
            sires_map[sid] = sire

    enriched = []
    for ins in result.items:
        data = InseminationResponse.model_validate(ins)
        animal = animals_map.get(ins.animal_id)
        if animal:
            data.animal_tag = animal.tag
            data.animal_name = animal.name
        sire = sires_map.get(ins.sire_catalog_id) if ins.sire_catalog_id else None
        if sire:
            data.sire_name = sire.name
        enriched.append(data)

    return {
        "items": enriched,
        "total": result.total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/technicians", response_model=list[str])
async def distinct_technicians_endpoint(
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Technicians already used, to suggest in the form."""
    technicians = await uow.inseminations.get_distinct_technicians(context.tenant_id)
    return technicians


@router.get("/pending-checks", response_model=list[InseminationResponse])
async def pending_pregnancy_checks_endpoint(
    min_days: int = Query(35, ge=0),
    max_days: int | None = Query(
        None, ge=0, description="Upper age in days; omit to include overdue services"
    ),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """PENDING services >= min_days old that are still the cow's current cycle."""
    pending = await get_pending_pregnancy_checks.execute(
        uow, context.tenant_id, min_days=min_days, max_days=max_days
    )
    items = [p.insemination for p in pending]
    animals_map = await uow.animals.get_many(context.tenant_id, {i.animal_id for i in items})
    sires_map = {}
    for sid in {ins.sire_catalog_id for ins in items if ins.sire_catalog_id}:
        sire = await uow.sire_catalog.get(context.tenant_id, sid)
        if sire:
            sires_map[sid] = sire

    enriched = []
    for p in pending:
        ins = p.insemination
        data = InseminationResponse.model_validate(ins)
        data.days_since_service = p.days_since_service
        animal = animals_map.get(ins.animal_id)
        if animal:
            data.animal_tag = animal.tag
            data.animal_name = animal.name
        sire = sires_map.get(ins.sire_catalog_id) if ins.sire_catalog_id else None
        if sire:
            data.sire_name = sire.name
        enriched.append(data)
    return enriched


@router.get("/{insemination_id}", response_model=InseminationResponse)
async def get_insemination_endpoint(
    insemination_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """One service."""
    record = await uow.inseminations.get(context.tenant_id, insemination_id)
    if not record:
        raise HTTPException(status_code=404, detail="Insemination not found")

    # Enrich with animal tag/name and sire name
    data = InseminationResponse.model_validate(record)
    animal = await uow.animals.get(context.tenant_id, record.animal_id)
    if animal:
        data.animal_tag = animal.tag
        data.animal_name = animal.name
    if record.sire_catalog_id:
        sire = await uow.sire_catalog.get(context.tenant_id, record.sire_catalog_id)
        if sire:
            data.sire_name = sire.name
    return data


async def _apply_service_date(uow, tenant_id: UUID, record, service_date: datetime) -> None:
    """Move a service to a new date, keeping everything derived from it in sync.

    The expected calving date is recomputed for pregnancies still on record, and
    the SERVICE event that marks this service on the animal timeline is moved
    along with it — otherwise the timeline would keep showing the old date.

    `occurred_at` is the only thing the event holds about the service. The bull,
    the method and the technician are not copied there: the timeline reads them
    from this record, so editing them needs no sync at all.
    """
    if service_date > datetime.now(UTC):
        raise HTTPException(status_code=422, detail="La fecha de servicio no puede ser futura")

    record.service_date = service_date
    if record.pregnancy_status == PregnancyStatus.CONFIRMED.value:
        record.expected_calving_date = local_date(service_date + timedelta(days=GESTATION_DAYS))

    if record.service_event_id:
        event = await uow.animal_events.get(tenant_id, record.service_event_id)
        if event:
            event.occurred_at = service_date
            await uow.animal_events.update(event)


@router.put("/{insemination_id}", response_model=InseminationResponse)
async def update_insemination_endpoint(
    insemination_id: UUID,
    payload: InseminationUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a service or its recorded result (ADMIN, MANAGER)."""
    if not context.role.can_update():
        raise PermissionDenied("Role not allowed to update inseminations")
    record = await uow.inseminations.get(context.tenant_id, insemination_id)
    if not record:
        raise HTTPException(status_code=404, detail="Insemination not found")

    update_data = payload.model_dump(exclude_unset=True)
    if "technician" in update_data:
        record.technician = update_data["technician"]
    if "notes" in update_data:
        record.notes = update_data["notes"]
    if "heat_detected" in update_data:
        record.heat_detected = update_data["heat_detected"]
    if "protocol" in update_data:
        record.protocol = update_data["protocol"]
    if "sire_catalog_id" in update_data:
        record.sire_catalog_id = update_data["sire_catalog_id"]
    if update_data.get("service_date") is not None:
        await _apply_service_date(uow, context.tenant_id, record, update_data["service_date"])

    record.bump_version()
    updated = await uow.inseminations.update(record)
    await uow.commit()
    return updated


@router.delete("/{insemination_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_insemination_endpoint(
    insemination_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Delete a service, and its event on the timeline (ADMIN)."""
    if not context.role.can_delete():
        raise PermissionDenied("Role not allowed to delete inseminations")
    record = await uow.inseminations.get(context.tenant_id, insemination_id)
    if not record:
        raise HTTPException(status_code=404, detail="Insemination not found")

    # The service is gone from reproduction, so it has to be gone from the
    # animal timeline too: a SERVICE event left behind would keep showing a
    # service that no longer exists. The link is dropped first because
    # `inseminations.service_event_id` is a FK to the row being removed.
    service_event_id = record.service_event_id
    record.service_event_id = None
    record.deleted_at = datetime.now(UTC)
    await uow.inseminations.delete(record)
    if service_event_id:
        await uow.animal_events.delete(context.tenant_id, service_event_id)
    await uow.commit()
    return None


@router.post("/{insemination_id}/pregnancy-check", response_model=InseminationResponse)
async def pregnancy_check_endpoint(
    insemination_id: UUID,
    payload: PregnancyCheckInput,
    background_tasks: BackgroundTasks,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Record the pregnancy check of a service (ADMIN, MANAGER, VETERINARIAN)."""
    if not context.role.can_record_reproduction():
        raise PermissionDenied("Role not allowed to record pregnancy checks")
    input_data = record_pregnancy_check.RecordPregnancyCheckInput(
        insemination_id=insemination_id,
        result=payload.result,
        check_date=payload.check_date,
        checked_by=payload.checked_by,
    )
    result = await record_pregnancy_check.execute(
        uow, context.tenant_id, input_data, actor_user_id=context.user_id
    )
    await uow.commit()

    # Dispatch notifications in background (post-commit)
    events = uow.drain_events()
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory and events:
        background_tasks.add_task(dispatch_events, session_factory, events)

    return result
