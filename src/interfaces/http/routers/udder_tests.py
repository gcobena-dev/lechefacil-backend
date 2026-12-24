from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from src.application.errors import NotFound, PermissionDenied
from src.application.services.udder_health import (
    count_by_classification,
    load_udder_status,
)
from src.domain.models.udder_test import QUARTERS, UdderTest, classify_udder
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.udder_tests import (
    AnimalUdderTestsResponse,
    HerdUdderItem,
    HerdUdderResponse,
    UdderAnimal,
    UdderQuarters,
    UdderTestCreate,
    UdderTestResponse,
    UdderTestUpdate,
)
from src.interfaces.middleware.auth_middleware import AuthContext
from src.utils.datetime_tz import local_today

router = APIRouter(prefix="/udder-tests", tags=["health"])
animal_router = APIRouter(prefix="/animals/{animal_id}/udder-tests", tags=["health"])


def to_response(t: UdderTest) -> UdderTestResponse:
    return UdderTestResponse(
        id=t.id,
        animal_id=t.animal_id,
        tested_on=t.tested_on,
        method=t.method,
        quarters=UdderQuarters(**{q: t.quarters.get(q) for q in QUARTERS}),
        scc=t.scc,
        notes=t.notes,
        positive=t.is_positive,
        positive_quarters=t.positive_quarters,
        recorded_by=t.recorded_by,
        created_at=t.created_at,
        updated_at=t.updated_at,
        version=t.version,
    )


@router.get("", response_model=HerdUdderResponse)
async def herd_udder_status(
    date_param: date | None = Query(None, alias="date"),
    classification: str | None = Query(None, description="CSV of SANA,INFECTADA,CRONICA,CURADA"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Classification of every active animal with tests, and counts per class."""
    on_date = date_param or local_today()
    status_by_animal = await load_udder_status(uow, context.tenant_id, on_date=on_date)
    animals = await uow.animals.get_many(context.tenant_id, status_by_animal.keys())
    statuses = await uow.animal_statuses.list_for_tenant(context.tenant_id)
    gone = {s.id for s in statuses if not s.is_active}
    live = [
        s
        for aid, s in status_by_animal.items()
        if aid in animals
        and animals[aid].disposition_at is None
        and animals[aid].status_id not in gone
    ]
    summary = count_by_classification(live)
    if classification:
        wanted = {c.strip().upper() for c in classification.split(",") if c.strip()}
        live = [s for s in live if s.classification in wanted]
    order = {"CRONICA": 0, "INFECTADA": 1, "CURADA": 2, "SANA": 3}
    live.sort(key=lambda s: (order.get(s.classification, 9), animals[s.animal_id].tag))
    items = [
        HerdUdderItem(
            animal=UdderAnimal(
                id=s.animal_id, tag=animals[s.animal_id].tag, name=animals[s.animal_id].name
            ),
            classification=s.classification,
            last_test=to_response(s.last_test),
            tests_count=s.tests_count,
        )
        for s in live
    ]
    return HerdUdderResponse(date=on_date, summary=summary, total=len(items), items=items)


@router.post("", response_model=UdderTestResponse, status_code=status.HTTP_201_CREATED)
async def create_udder_test(
    payload: UdderTestCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Record an udder test (ADMIN, MANAGER, VETERINARIAN)."""
    if not context.role.can_write_health():
        raise PermissionDenied("Role not allowed to record udder tests")
    if not await uow.animals.get(context.tenant_id, payload.animal_id):
        raise NotFound("Animal not found")
    test = UdderTest.create(
        context.tenant_id,
        payload.animal_id,
        payload.tested_on,
        method=payload.method,
        quarters=payload.quarters.model_dump(),
        scc=payload.scc,
        notes=payload.notes,
        recorded_by=context.user_id,
    )
    created = await uow.udder_tests.add(test)
    await uow.commit()
    return to_response(created)


@router.get("/{test_id}", response_model=UdderTestResponse)
async def get_udder_test(
    test_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """One udder test."""
    test = await uow.udder_tests.get(context.tenant_id, test_id)
    if not test:
        raise NotFound("Udder test not found")
    return to_response(test)


@router.put("/{test_id}", response_model=UdderTestResponse)
async def update_udder_test(
    test_id: UUID,
    payload: UdderTestUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit an udder test (ADMIN, MANAGER, VETERINARIAN)."""
    if not context.role.can_write_health():
        raise PermissionDenied("Role not allowed to edit udder tests")
    test = await uow.udder_tests.get(context.tenant_id, test_id)
    if not test:
        raise NotFound("Udder test not found")
    data = payload.model_dump(exclude_unset=True)
    if data.get("tested_on"):
        test.tested_on = data["tested_on"]
    if data.get("method"):
        test.method = data["method"]
    if "quarters" in data and data["quarters"] is not None:
        test.quarters = {**test.quarters, **payload.quarters.model_dump(exclude_unset=True)}
    if "scc" in data:
        test.scc = data["scc"]
    if "notes" in data:
        test.notes = data["notes"]
    test.bump_version()
    updated = await uow.udder_tests.update(test)
    await uow.commit()
    return to_response(updated)


@router.delete("/{test_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_udder_test(
    test_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Delete an udder test (ADMIN)."""
    if not context.role.can_delete_health():
        raise PermissionDenied("Role not allowed to delete udder tests")
    test = await uow.udder_tests.get(context.tenant_id, test_id)
    if not test:
        raise NotFound("Udder test not found")
    test.deleted_at = datetime.now(UTC)
    test.bump_version()
    await uow.udder_tests.update(test)
    await uow.commit()


@animal_router.get("", response_model=AnimalUdderTestsResponse)
async def list_animal_udder_tests(
    animal_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Udder tests of an animal."""
    if not await uow.animals.get(context.tenant_id, animal_id):
        raise NotFound("Animal not found")
    tests = await uow.udder_tests.list(context.tenant_id, animal_ids=[animal_id])
    return AnimalUdderTestsResponse(
        animal_id=animal_id,
        classification=classify_udder(tests),
        items=[to_response(t) for t in tests],
    )
