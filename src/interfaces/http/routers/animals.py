from __future__ import annotations

from datetime import date as DtDate
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)

from src.application.errors import PermissionDenied
from src.application.events.dispatcher import dispatch_events
from src.application.services.growth import growth_by_animal
from src.application.services.herd_status import load_herd_status
from src.application.use_cases.animals import (
    create_animal,
    delete_animal,
    get_animal,
    get_animal_summary,
    list_animals,
    update_animal,
)
from src.domain.value_objects.owner_type import OwnerType
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.animals import (
    AnimalCreate,
    AnimalResponse,
    AnimalsListResponse,
    AnimalsSummary,
    AnimalSummaryResponse,
    AnimalUpdate,
    AnimalValueResponse,
)
from src.interfaces.http.schemas.attachments import (
    AttachmentResponse,
    CreatePhotoRequest,
    PresignUploadRequest,
    PresignUploadResponse,
)
from src.utils.datetime_tz import local_today

router = APIRouter(prefix="/animals", tags=["animals"])


def _add_growth(data: dict, g) -> None:
    """Category, last weight and daily gain (computed live, services/growth)."""
    if g is None:
        return
    data["category"] = g.category
    if g.stats is not None and g.stats.last is not None:
        data["last_weight_kg"] = g.stats.last_weight_kg
        data["last_weight_date"] = g.stats.last.date
        data["adg_kg_day"] = g.stats.adg_last


async def _ensure_sire_in_catalog(uow, tenant_id: UUID, sire_catalog_id: UUID | None) -> None:
    if sire_catalog_id and not await uow.sire_catalog.get(tenant_id, sire_catalog_id):
        raise HTTPException(status_code=400, detail="Invalid sire_catalog_id")


# Safety net for the labels endpoint: herds have a handful of labels, so this is
# only there to keep the payload bounded if someone goes wild with the tagging.
MAX_LABEL_SUGGESTIONS = 200


@router.get("/next-tag")
async def get_next_tag(
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> dict[str, str]:
    """Generate next available tag number for the tenant."""
    # Get all animals for tenant using pagination
    all_animals = []
    cursor = None

    while True:
        result = await list_animals.execute(
            uow,
            context.tenant_id,
            limit=100,
            cursor=cursor,
            status_codes=None,
        )
        all_animals.extend(result.items)

        if result.next_cursor is None:
            break
        cursor = result.next_cursor

    # Find numeric tags and get the maximum
    numeric_tags = []
    for animal in all_animals:
        try:
            # Try to parse tag as integer
            tag_num = int(animal.tag)
            numeric_tags.append(tag_num)
        except (ValueError, AttributeError):
            # Skip non-numeric tags
            pass

    # Generate next tag
    if numeric_tags:
        next_num = max(numeric_tags) + 1
    else:
        next_num = 1

    # Format with leading zeros (e.g., "001", "002", etc.)
    next_tag = str(next_num).zfill(3)

    return {"next_tag": next_tag}


@router.get("/", response_model=AnimalsListResponse)
async def list_animals_endpoint(
    request: Request,
    limit: int = Query(10, ge=1, le=500),
    cursor: str | None = Query(None),
    offset: int | None = Query(None, ge=0),
    page: int | None = Query(
        None,
        ge=1,
        description="Page number (1-based). If provided, uses offset pagination and returns total.",
    ),
    sort_by: str | None = Query(
        None,
        description=("Sort by one of: tag, name, breed, age, lot, classification, days_in_milk"),
    ),
    sort_dir: str | None = Query(None, description="Sort direction: asc or desc (default asc)"),
    status_codes: list[str] = Query(
        None, description="Filter by status codes. Repeat param or use comma-separated"
    ),
    q: str | None = Query(
        None,
        description="Text search across tag, name, breed, lot",
    ),
    search: str | None = Query(
        None,
        description="Alias of q for text search",
    ),
    breed_ids: str | None = Query(None, description="CSV of breed UUIDs"),
    lot_ids: str | None = Query(None, description="CSV of lot UUIDs"),
    sex: str | None = Query(None, description="CSV: FEMALE,MALE"),
    labels: str | None = Query(None, description="CSV of animal labels"),
    in_milk_withdrawal: bool | None = Query(None),
    repro_status: str | None = Query(
        None,
        description="CSV of NOVILLA,VACIA,SERVIDA,PRENADA,SECA,FRESCA,DESCARTE (live)",
    ),
    category: str | None = Query(
        None, description="CSV of TERNERO,TERNERA,TORETE,NOVILLO,TORO,VACONA,VACA (live)"
    ),
    purpose: str | None = Query(None, description="CSV of LECHE,CARNE,DOBLE (live)"),
    format: Literal["json", "xlsx"] = Query(
        "json", description="xlsx: every animal matching the filters, as an Excel file"
    ),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AnimalsListResponse:
    """Animals of the farm, with filters, sorting and their live status."""
    cursor_uuid = UUID(cursor) if cursor else None
    # Best-effort storage service for signed URLs (may be missing in tests)
    storage_svc = getattr(getattr(request.app, "state", None), "storage_service", None)
    # Normalize comma-separated single value into list
    if status_codes and len(status_codes) == 1 and "," in status_codes[0]:
        status_codes = [code.strip() for code in status_codes[0].split(",") if code.strip()]

    # Resolve search term preferring q, then search
    text_search = q if q is not None else search

    # Parse comma-separated filter params
    def _csv(value: str | None) -> list[str] | None:
        if not value:
            return None
        items = [v.strip() for v in value.split(",") if v.strip()]
        return items or None

    def _csv_uuid(value: str | None) -> list[UUID] | None:
        items = _csv(value)
        if not items:
            return None
        parsed: list[UUID] = []
        for item in items:
            try:
                parsed.append(UUID(item))
            except ValueError:
                continue
        return parsed or None

    export = format == "xlsx"
    if export:
        limit, offset, page, cursor_uuid = 100_000, 0, None, None
    # If page is provided (and no explicit offset), translate to offset-based pagination
    if page is not None and offset is None:
        offset = (page - 1) * limit
        # When using offset pagination, ignore cursor to avoid mixed modes
        cursor_uuid = None

    result = await list_animals.execute(
        uow,
        context.tenant_id,
        limit=limit,
        cursor=cursor_uuid,
        offset=offset,
        status_codes=status_codes,
        sort_by=sort_by,
        sort_dir=sort_dir,
        search=text_search,
        breed_ids=_csv_uuid(breed_ids),
        lot_ids=_csv_uuid(lot_ids),
        sexes=_csv(sex),
        labels=_csv(labels),
        in_milk_withdrawal=in_milk_withdrawal,
        include_summary=True,
        repro_statuses=_csv(repro_status),
        categories=_csv(category),
        purposes=_csv(purpose),
        max_limit=limit if export else 500,
    )
    # Enrich with primary_photo_url, photos_count, and
    # status fields (code, text, description)
    # Load statuses if table exists; otherwise continue
    # without them (tests may not have seeded/migrated)
    try:
        statuses = await uow.animal_statuses.list_for_tenant(context.tenant_id)
        status_by_id = {s.id: s for s in statuses}
    except Exception:
        status_by_id = {}
    # Preload breeds and lots to enrich IDs by name (best-effort)
    try:
        breeds = await uow.breeds.list_for_tenant(context.tenant_id)
        breed_by_name = {b.name.lower(): b for b in breeds}
    except Exception:
        breed_by_name = {}
    try:
        lots = await uow.lots.list_for_tenant(context.tenant_id)
        lot_by_name = {lot.name.lower(): lot for lot in lots}
    except Exception:
        lot_by_name = {}

    withdrawals = await uow.health_records.withdrawals_by_animal(
        context.tenant_id, animal_ids=[item.id for item in result.items]
    )
    herd_status = await load_herd_status(
        uow,
        context.tenant_id,
        result.items,
        local_today(),
        status_code_by_id={sid: st.code for sid, st in status_by_id.items()},
    )
    growth = await growth_by_animal(
        uow, context.tenant_id, result.items, local_today(), herd_status
    )
    enriched_items = []
    for item in result.items:
        primary, count = None, None
        if not export:  # photos are not exported
            primary = await uow.attachments.get_primary_for_owner(
                context.tenant_id, OwnerType.ANIMAL, item.id
            )
            count = await uow.attachments.count_for_owner(
                context.tenant_id, OwnerType.ANIMAL, item.id
            )
        signed_url: str | None = None
        if primary and storage_svc:
            try:
                signed_url = await storage_svc.get_public_url(primary.storage_key)
            except Exception:
                signed_url = None
        data = AnimalResponse.model_validate(item).model_dump()
        # add derived status details
        sid = data.get("status_id")
        if sid and sid in status_by_id:
            status = status_by_id[sid]
            data["status_code"] = status.code
            # default to Spanish for now; later can use Accept-Language or query param
            data["status"] = status.get_name("es")
            data["status_desc"] = status.get_description("es")
        else:
            data["status_code"] = None
            data["status"] = None
            data["status_desc"] = None
        data["photo_url"] = primary.storage_key if primary else None  # backward compat
        # Add breed_id / lot_id by name match (optional enrichment)
        if data.get("breed"):
            b = breed_by_name.get(str(data["breed"]).lower())
            if b:
                data["breed_id"] = b.id
        if data.get("lot"):
            lot_obj = lot_by_name.get(str(data["lot"]).lower())
            if lot_obj:
                data["lot_id"] = lot_obj.id
        data["primary_photo_url"] = primary.storage_key if primary else None
        data["primary_photo_signed_url"] = signed_url
        data["photos_count"] = count
        data["withdrawal_until"] = withdrawals.get(item.id)
        data["in_milk_withdrawal"] = item.id in withdrawals
        hs = herd_status.get(item.id)
        if hs:
            data["repro_status"] = hs.repro_status
            data["days_in_milk"] = hs.days_in_milk
            data["lactation_number"] = hs.lactation_number
        _add_growth(data, growth.get(item.id))
        enriched_items.append(AnimalResponse.model_validate(data))
    items = enriched_items
    if export:
        from src.infrastructure.export.xlsx import xlsx_response
        from src.interfaces.http.exports import animals_sheet

        return xlsx_response(f"animales_{local_today().isoformat()}", [animals_sheet(items)])
    next_cursor = str(result.next_cursor) if result.next_cursor else None

    # Summary counters to power the animals page header.
    # Computed filter-aware in the use case so the cards match the filters.
    summary = None
    if result.summary is not None:
        summary = AnimalsSummary(
            production=result.summary.production,
            withdrawn=result.summary.withdrawn,
            other=result.summary.other,
            total=result.summary.total,
        )

    return AnimalsListResponse(
        items=items,
        next_cursor=next_cursor,
        total=result.total,
        summary=summary,
    )


@router.post("/", response_model=AnimalResponse, status_code=status.HTTP_201_CREATED)
async def create_animal_endpoint(
    payload: AnimalCreate,
    background_tasks: BackgroundTasks,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AnimalResponse:
    """Create an animal (ADMIN, MANAGER)."""
    # Try to resolve legacy status string to status_id if provided
    status_id = payload.status_id
    if status_id is None and getattr(payload, "status", None):
        try:
            s = await uow.animal_statuses.get_by_code(context.tenant_id, payload.status)  # type: ignore[arg-type]
            if s:
                status_id = s.id
        except Exception:
            # Ignore mapping errors in environments without statuses table
            pass

    # Resolve optional breed_id / lot_id to legacy name fields
    breed_name = payload.breed
    try:
        if getattr(payload, "breed_id", None):
            b = await uow.breeds.get(context.tenant_id, payload.breed_id)
            if not b or not b.active:
                from fastapi import HTTPException

                raise HTTPException(status_code=400, detail="Invalid breed_id")
            breed_name = b.name
    except Exception:
        pass

    lot_name = payload.lot
    try:
        if getattr(payload, "lot_id", None):
            lot_obj = await uow.lots.get(context.tenant_id, payload.lot_id)
            if not lot_obj or not lot_obj.active:
                from fastapi import HTTPException

                raise HTTPException(status_code=400, detail="Invalid lot_id")
            lot_name = lot_obj.name
    except Exception:
        pass
    await _ensure_sire_in_catalog(uow, context.tenant_id, payload.sire_catalog_id)

    result = await create_animal.execute(
        uow,
        context.tenant_id,
        context.role,
        context.user_id,
        create_animal.CreateAnimalInput(
            tag=payload.tag,
            name=payload.name,
            breed=breed_name,
            breed_variant=payload.breed_variant,
            breed_id=getattr(payload, "breed_id", None),
            birth_date=payload.birth_date,
            lot=lot_name,
            current_lot_id=getattr(payload, "lot_id", None),
            status_id=status_id,
            photo_url=payload.photo_url,
            labels=payload.labels,
            # Genealogy fields
            sex=payload.sex,
            dam_id=payload.dam_id,
            sire_id=payload.sire_id,
            sire_catalog_id=payload.sire_catalog_id,
            external_sire_code=payload.external_sire_code,
            external_sire_registry=payload.external_sire_registry,
            purpose=payload.purpose,
        ),
    )
    # Enrich response with legacy status fallback if enrichment cannot be done later
    data = AnimalResponse.model_validate(result).model_dump()
    if data.get("status") is None and getattr(payload, "status", None):
        data["status"] = payload.status
    # best-effort IDs
    try:
        if data.get("breed"):
            b = await uow.breeds.find_by_name(context.tenant_id, data["breed"])  # type: ignore[arg-type]
            if b:
                data["breed_id"] = b.id
        if data.get("lot"):
            lot = await uow.lots.find_by_name(context.tenant_id, data["lot"])  # type: ignore[arg-type]
            if lot:
                data["lot_id"] = lot.id
    except Exception:
        pass
    # Dispatch notifications in background (post-commit)
    events = uow.drain_events()
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory and events:
        background_tasks.add_task(dispatch_events, session_factory, events)
    return AnimalResponse.model_validate(data)


@router.get("/{animal_id}/summary", response_model=AnimalSummaryResponse)
async def get_animal_summary_endpoint(
    animal_id: UUID,
    date_param: DtDate | None = Query(None, alias="date"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AnimalSummaryResponse:
    """Reproductive status, days in milk, key dates, withdrawal and udder (live)."""
    s = await get_animal_summary.execute(
        uow, context.tenant_id, animal_id, date_param or local_today()
    )
    h = s.herd
    return AnimalSummaryResponse(
        animal_id=s.animal_id,
        date=s.date,
        repro_status=h.repro_status,
        days_in_milk=h.days_in_milk,
        lactation_number=h.lactation_number,
        lactation_id=h.lactation_id,
        last_calving_date=h.last_calving_date,
        last_service_id=h.last_service_id,
        last_service_date=h.last_service_date,
        last_service_status=h.last_service_status,
        days_since_service=h.days_since_service,
        pregnant=h.pregnant,
        expected_calving_date=h.expected_calving_date,
        dry_off_date=h.dry_off_date,
        next_heat_date=h.next_heat_date,
        in_milk_withdrawal=s.withdrawal_until is not None,
        withdrawal_until=s.withdrawal_until,
        udder_status=s.udder_status,
        last_udder_test_on=s.last_udder_test_on,
        last_weight=s.last_weight,
        last_weight_date=s.last_weight_date,
        adg_last_kg_day=s.adg_last_kg_day,
    )


@router.get("/{animal_id}", response_model=AnimalResponse)
async def get_animal_endpoint(
    animal_id: UUID,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AnimalResponse:
    """One animal with its live status."""
    result = await get_animal.execute(uow, context.tenant_id, animal_id)
    primary = await uow.attachments.get_primary_for_owner(
        context.tenant_id, OwnerType.ANIMAL, animal_id
    )
    storage_svc = getattr(getattr(request.app, "state", None), "storage_service", None)
    signed_url: str | None = None
    if primary and storage_svc:
        try:
            signed_url = await storage_svc.get_public_url(primary.storage_key)
        except Exception:
            signed_url = None
    data = AnimalResponse.model_validate(result).model_dump()
    # add derived status fields
    if data.get("status_id"):
        try:
            statuses = await uow.animal_statuses.list_for_tenant(context.tenant_id)
            status_by_id = {s.id: s for s in statuses}
            s = status_by_id.get(data["status_id"])  # may be None if missing
            if s:
                data["status_code"] = s.code
                data["status"] = s.get_name("es")
                data["status_desc"] = s.get_description("es")
        except Exception:
            # If statuses table is missing in certain environments/tests, skip enrichment
            pass
    data["lot_id"] = result.current_lot_id
    # Genealogy: resolve the parents so the detail view can show and link them
    for field, parent_id in (("dam", data.get("dam_id")), ("sire", data.get("sire_id"))):
        if not parent_id:
            continue
        parent = await uow.animals.get(context.tenant_id, parent_id)
        if parent:
            data[f"{field}_tag"] = parent.tag
            data[f"{field}_name"] = parent.name
    # A sire can live in the herd, in the reproduction catalog, or in both
    # (catalog entry linked to the herd bull): resolve whichever side is
    # missing so the view can link to each one that exists.
    sire_entry = None
    if data.get("sire_catalog_id"):
        sire_entry = await uow.sire_catalog.get(context.tenant_id, data["sire_catalog_id"])
    elif data.get("sire_id"):
        sire_entry = await uow.sire_catalog.get_by_animal(context.tenant_id, data["sire_id"])
    if sire_entry:
        data["sire_catalog_id"] = sire_entry.id
        data["sire_catalog_name"] = sire_entry.name
        if sire_entry.animal_id and not data.get("sire_id"):
            herd_bull = await uow.animals.get(context.tenant_id, sire_entry.animal_id)
            if herd_bull:
                data["sire_id"] = herd_bull.id
                data["sire_tag"] = herd_bull.tag
                data["sire_name"] = herd_bull.name
    data["photo_url"] = primary.storage_key if primary else None
    data["primary_photo_signed_url"] = signed_url
    withdrawals = await uow.health_records.withdrawals_by_animal(
        context.tenant_id, animal_ids=[result.id]
    )
    data["withdrawal_until"] = withdrawals.get(result.id)
    data["in_milk_withdrawal"] = result.id in withdrawals
    herd = await load_herd_status(uow, context.tenant_id, [result], local_today())
    hs = herd.get(result.id)
    if hs:
        data["repro_status"] = hs.repro_status
        data["days_in_milk"] = hs.days_in_milk
        data["lactation_number"] = hs.lactation_number
    growth = await growth_by_animal(uow, context.tenant_id, [result], local_today(), herd)
    _add_growth(data, growth.get(result.id))
    return AnimalResponse.model_validate(data)


@router.put("/{animal_id}", response_model=AnimalResponse)
async def update_animal_endpoint(
    animal_id: UUID,
    payload: AnimalUpdate,
    background_tasks: BackgroundTasks,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AnimalResponse:
    """Edit an animal (ADMIN, MANAGER). `version` must be the current one."""
    # Try to resolve legacy status string to status_id if provided
    status_id = payload.status_id
    if status_id is None and getattr(payload, "status", None):
        try:
            s = await uow.animal_statuses.get_by_code(context.tenant_id, payload.status)  # type: ignore[arg-type]
            if s:
                status_id = s.id
        except Exception:
            pass

    # Resolve optional breed_id / lot_id
    updates = {
        "version": payload.version,
        "name": payload.name,
        "breed": payload.breed,
        "breed_variant": payload.breed_variant,
        "breed_id": getattr(payload, "breed_id", None),
        "birth_date": payload.birth_date,
        "lot": payload.lot,
        "current_lot_id": getattr(payload, "lot_id", None),
        "status_id": status_id,
        "photo_url": payload.photo_url,
        "labels": payload.labels,
        # Genealogy fields
        "sex": payload.sex,
        "dam_id": payload.dam_id,
        "sire_id": payload.sire_id,
        "sire_catalog_id": payload.sire_catalog_id,
        "external_sire_code": payload.external_sire_code,
        "external_sire_registry": payload.external_sire_registry,
        "purpose": payload.purpose,
    }
    try:
        if getattr(payload, "breed_id", None):
            b = await uow.breeds.get(context.tenant_id, payload.breed_id)
            if not b or not b.active:
                from fastapi import HTTPException

                raise HTTPException(status_code=400, detail="Invalid breed_id")
            updates["breed"] = b.name
    except Exception:
        pass
    try:
        if getattr(payload, "lot_id", None):
            lot_obj = await uow.lots.get(context.tenant_id, payload.lot_id)
            if not lot_obj or not lot_obj.active:
                from fastapi import HTTPException

                raise HTTPException(status_code=400, detail="Invalid lot_id")
            updates["lot"] = lot_obj.name
    except Exception:
        pass
    await _ensure_sire_in_catalog(uow, context.tenant_id, payload.sire_catalog_id)

    # A field the client sent as null means "blank this out"; a field it did not
    # send at all must stay untouched. `model_fields_set` is the only thing that
    # tells the two apart.
    sent = payload.model_fields_set
    clear_fields = {
        use_case_field
        for payload_field, use_case_field in (
            ("name", "name"),
            ("breed", "breed"),
            ("breed_variant", "breed_variant"),
            ("breed_id", "breed_id"),
            ("birth_date", "birth_date"),
            ("lot", "lot"),
            ("lot_id", "current_lot_id"),
            ("photo_url", "photo_url"),
            ("sex", "sex"),
            ("dam_id", "dam_id"),
            ("sire_id", "sire_id"),
            ("sire_catalog_id", "sire_catalog_id"),
            ("external_sire_code", "external_sire_code"),
            ("external_sire_registry", "external_sire_registry"),
            ("purpose", "purpose"),
        )
        if payload_field in sent and getattr(payload, payload_field, None) is None
    }
    # Clearing an id has to drop the denormalised name stored beside it.
    if "current_lot_id" in clear_fields:
        clear_fields.add("lot")
    if "breed_id" in clear_fields:
        clear_fields.add("breed")

    result = await update_animal.execute(
        uow,
        context.tenant_id,
        context.role,
        context.user_id,
        animal_id,
        update_animal.UpdateAnimalInput(**updates, clear_fields=frozenset(clear_fields)),
    )
    data = AnimalResponse.model_validate(result).model_dump()
    if data.get("status") is None and getattr(payload, "status", None):
        data["status"] = payload.status
    # best-effort IDs
    try:
        if data.get("breed"):
            b = await uow.breeds.find_by_name(context.tenant_id, data["breed"])  # type: ignore[arg-type]
            if b:
                data["breed_id"] = b.id
        if data.get("lot"):
            lot = await uow.lots.find_by_name(context.tenant_id, data["lot"])  # type: ignore[arg-type]
            if lot:
                data["lot_id"] = lot.id
    except Exception:
        pass
    # Dispatch notifications in background (post-commit)
    events = uow.drain_events()
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory and events:
        background_tasks.add_task(dispatch_events, session_factory, events)
    return AnimalResponse.model_validate(data)


@router.put("/{animal_id}/lot", response_model=AnimalResponse)
async def set_animal_lot(
    animal_id: UUID,
    payload: dict,
    background_tasks: BackgroundTasks,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AnimalResponse:
    """Move an animal to a lot, or out of any with `lot_id: null` (ADMIN, MANAGER)."""
    from pydantic import BaseModel

    class SetLotPayload(BaseModel):
        lot_id: UUID | None
        version: int

    req = SetLotPayload(**payload)
    lot_name: str | None = None
    if req.lot_id is not None:
        lot = await uow.lots.get(context.tenant_id, req.lot_id)
        if not lot or not lot.active:
            from src.application.errors import ValidationError

            raise ValidationError("Invalid lot_id")
        lot_name = lot.name

    result = await update_animal.execute(
        uow,
        context.tenant_id,
        context.role,
        context.user_id,
        animal_id,
        update_animal.UpdateAnimalInput(
            version=req.version,
            lot=lot_name,
            current_lot_id=req.lot_id,
            # `lot_id: null` on this endpoint means "take the animal out of its
            # lot", which only works if the null actually reaches the update.
            clear_fields=(
                frozenset({"current_lot_id", "lot"}) if req.lot_id is None else frozenset()
            ),
        ),
    )
    data = AnimalResponse.model_validate(result).model_dump()
    # Enrich lot_id
    if lot_name:
        data["lot_id"] = req.lot_id
    else:
        data["lot_id"] = None
    # Dispatch notifications in background (post-commit)
    events = uow.drain_events()
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory and events:
        background_tasks.add_task(dispatch_events, session_factory, events)
    return AnimalResponse.model_validate(data)


@router.delete("/{animal_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_animal_endpoint(
    animal_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> Response:
    """Delete an animal (ADMIN)."""
    await delete_animal.execute(uow, context.tenant_id, context.role, animal_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _round2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@router.get("/{animal_id}/value", response_model=AnimalValueResponse)
async def animal_value_for_date(
    animal_id: UUID,
    date: str = Query(description="ISO date, e.g. 2025-01-01"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AnimalValueResponse:
    """Value of the animal's milk on a day (ADMIN)."""
    if not context.role.can_see_money():
        raise PermissionDenied("Role not allowed to see financial data")
    the_date = DtDate.fromisoformat(date)
    prods = await uow.milk_productions.list(
        context.tenant_id, date_from=the_date, date_to=the_date, animal_id=animal_id
    )
    total_l = sum((p.volume_l for p in prods), Decimal("0"))
    # Resolve price from actual deliveries (weighted avg), else from price table/defaults
    deliveries = await uow.milk_deliveries.list(
        context.tenant_id, date_from=the_date, date_to=the_date, buyer_id=None
    )
    price: Decimal | None = None
    currency = "USD"
    source = "deliveries_average"
    if deliveries:
        total_amount = sum((d.amount for d in deliveries), Decimal("0"))
        total_deliv_l = sum((d.volume_l for d in deliveries), Decimal("0"))
        if total_deliv_l > 0:
            price = (total_amount / total_deliv_l).quantize(Decimal("0.0001"))
            currency = deliveries[0].currency
    if price is None:
        # Fallback to configured daily price (prefer default buyer if configured)
        from src.application.services.milk_pricing import resolve_milk_price

        cfg = await uow.tenant_config.get(context.tenant_id)
        resolved = await resolve_milk_price(
            uow, context.tenant_id, the_date, cfg.default_buyer_id if cfg else None, cfg
        )
        price = resolved.price_per_l
        currency = resolved.currency
        source = "price_daily" if resolved.source in {"buyer", "general"} else "tenant_default"
    if price is None:
        from src.application.errors import ValidationError

        raise ValidationError(
            "No price available for this date (no deliveries, no daily price, no tenant default)"
        )
    amount = _round2(total_l * price)
    return AnimalValueResponse(
        animal_id=animal_id,
        date=the_date,
        total_volume_l=total_l,
        price_per_l=price,
        currency=currency,
        amount=amount,
        source=source,
    )


@router.post("/{animal_id}/photos/uploads", response_model=PresignUploadResponse)
async def presign_photo_upload(
    animal_id: UUID,
    payload: PresignUploadRequest,
    background: BackgroundTasks,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> PresignUploadResponse:
    """URL to upload a photo of the animal (ADMIN, MANAGER)."""
    if not context.role.can_update():
        raise PermissionDenied("Role not allowed to upload photos")
    import uuid

    # Generate unique file ID for the upload
    file_id = uuid.uuid4()
    storage_key = f"tenants/{context.tenant_id}/animals/{animal_id}/uploads/{file_id}"
    try:
        svc = request.app.state.storage_service
    except AttributeError as exc:
        raise RuntimeError("Storage service not configured") from exc
    presigned = await svc.get_presigned_upload(storage_key, payload.content_type)
    return PresignUploadResponse(
        upload_url=presigned.upload_url,
        storage_key=presigned.storage_key,
        fields=presigned.fields,
    )


@router.post(
    "/{animal_id}/photos",
    response_model=AttachmentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def confirm_photo(
    animal_id: UUID,
    payload: CreatePhotoRequest,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AttachmentResponse:
    """Attach an uploaded photo to the animal (ADMIN, MANAGER)."""
    from src.domain.models.attachment import Attachment

    if not context.role.can_update():
        from src.application.errors import PermissionDenied

        raise PermissionDenied("Role not allowed to upload photos")
    attachment = Attachment.create(
        tenant_id=context.tenant_id,
        owner_type=OwnerType.ANIMAL,
        owner_id=animal_id,
        kind="photo",
        storage_key=payload.storage_key,
        mime_type=payload.mime_type,
        size_bytes=payload.size_bytes,
        title=payload.title,
        description=payload.description,
        is_primary=payload.is_primary,
        position=payload.position,
    )
    created = await uow.attachments.add(attachment)
    if payload.is_primary:
        await uow.attachments.set_primary(
            context.tenant_id, OwnerType.ANIMAL, animal_id, created.id
        )
    await uow.commit()
    try:
        svc = request.app.state.storage_service
    except AttributeError as exc:
        raise RuntimeError("Storage service not configured") from exc
    url = await svc.get_public_url(created.storage_key)
    return AttachmentResponse(
        id=created.id,
        url=url,
        title=created.title,
        description=created.description,
        is_primary=created.is_primary,
        position=created.position,
        mime_type=created.mime_type,
        size_bytes=created.size_bytes,
        created_at=created.created_at,
    )


@router.get("/{animal_id}/photos", response_model=list[AttachmentResponse])
async def list_photos(
    animal_id: UUID,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> list[AttachmentResponse]:
    """Photos of an animal."""
    try:
        svc = request.app.state.storage_service
    except AttributeError as exc:
        raise RuntimeError("Storage service not configured") from exc
    items = await uow.attachments.list_for_owner(context.tenant_id, OwnerType.ANIMAL, animal_id)
    results: list[AttachmentResponse] = []
    for a in items:
        url = await svc.get_public_url(a.storage_key)
        results.append(
            AttachmentResponse(
                id=a.id,
                url=url,
                title=a.title,
                description=a.description,
                is_primary=a.is_primary,
                position=a.position,
                mime_type=a.mime_type,
                size_bytes=a.size_bytes,
                created_at=a.created_at,
            )
        )
    return results


@router.put("/{animal_id}/photos/{photo_id}", response_model=AttachmentResponse)
async def update_photo(
    animal_id: UUID,
    photo_id: UUID,
    payload: CreatePhotoRequest,
    request: Request,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> AttachmentResponse:
    """Edit a photo of an animal (ADMIN, MANAGER)."""
    if not context.role.can_update():
        from src.application.errors import PermissionDenied

        raise PermissionDenied("Role not allowed to update photos")
    updated = await uow.attachments.update_metadata(
        context.tenant_id,
        photo_id,
        title=payload.title,
        description=payload.description,
        position=payload.position,
        is_primary=payload.is_primary,
    )
    if not updated:
        from src.application.errors import NotFound

        raise NotFound("Photo not found")
    if payload.is_primary:
        await uow.attachments.set_primary(context.tenant_id, OwnerType.ANIMAL, animal_id, photo_id)
        await uow.commit()
    try:
        svc = request.app.state.storage_service
    except AttributeError as exc:
        raise RuntimeError("Storage service not configured") from exc
    url = await svc.get_public_url(updated.storage_key)
    return AttachmentResponse(
        id=updated.id,
        url=url,
        title=updated.title,
        description=updated.description,
        is_primary=updated.is_primary,
        position=updated.position,
        mime_type=updated.mime_type,
        size_bytes=updated.size_bytes,
        created_at=updated.created_at,
    )


@router.delete("/{animal_id}/photos/{photo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_photo(
    animal_id: UUID,
    photo_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> Response:
    """Delete a photo of an animal (ADMIN)."""
    if not context.role.can_delete():
        from src.application.errors import PermissionDenied

        raise PermissionDenied("Role not allowed to delete photos")
    ok = await uow.attachments.soft_delete(context.tenant_id, photo_id)
    if not ok:
        from src.application.errors import NotFound

        raise NotFound("Photo not found")
    await uow.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/labels/suggestions")
async def get_label_suggestions(
    q: str = Query("", description="Search query for labels"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
) -> list[str]:
    """Every label in use across the tenant's animals, optionally matching `q`.

    The filter dropdowns expect the complete list, so this resolves the labels
    with one query instead of walking the paginated animal listing.
    """
    labels = await uow.animals.list_labels(context.tenant_id)

    # Filter labels based on query (case-insensitive)
    if q:
        query_lower = q.lower()
        labels = [label for label in labels if query_lower in label.lower()]

    return labels[:MAX_LABEL_SUGGESTIONS]
