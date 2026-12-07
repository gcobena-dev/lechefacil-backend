"""Animal weighings and live daily gain."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from src.application.errors import NotFound, PermissionDenied, ValidationError
from src.application.services.weights import WeightStats, stats_by_animal, weight_stats
from src.domain.models.animal_weight import AnimalWeight
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.weights import (
    AnimalWeightsResponse,
    HerdWeightItem,
    HerdWeightsResponse,
    WeightAnimal,
    WeightCreate,
    WeightGain,
    WeightResponse,
    WeightUpdate,
)

animal_router = APIRouter(prefix="/animals/{animal_id}/weights", tags=["weights"])
router = APIRouter(prefix="/weights", tags=["weights"])


def to_response(w: AnimalWeight) -> WeightResponse:
    return WeightResponse(
        id=w.id,
        animal_id=w.animal_id,
        date=w.date,
        weight_kg=float(w.weight_kg),
        method=w.method,
        notes=w.notes,
        recorded_by=w.recorded_by,
        created_at=w.created_at,
        updated_at=w.updated_at,
        version=w.version,
    )


def gain(stats: WeightStats) -> WeightGain:
    return WeightGain(
        count=stats.count,
        last_weight_kg=stats.last_weight_kg,
        last_weight_date=stats.last.date if stats.last else None,
        adg_last_kg_day=stats.adg_last,
        adg_period_kg_day=stats.adg_period,
        first_weight_date=stats.first.date if stats.first else None,
    )


async def _animal_or_404(uow, tenant_id, animal_id):
    animal = await uow.animals.get(tenant_id, animal_id)
    if not animal:
        raise NotFound("Animal not found")
    return animal


async def _weight_or_404(uow, tenant_id, animal_id, weight_id) -> AnimalWeight:
    w = await uow.animal_weights.get(tenant_id, weight_id)
    if not w or w.animal_id != animal_id:
        raise NotFound("Weight not found")
    return w


@animal_router.get("", response_model=AnimalWeightsResponse)
async def list_animal_weights(
    animal_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    await _animal_or_404(uow, context.tenant_id, animal_id)
    weights = await uow.animal_weights.list(context.tenant_id, animal_ids=[animal_id])
    return AnimalWeightsResponse(
        animal_id=animal_id,
        gain=gain(weight_stats(weights)),
        items=[to_response(w) for w in reversed(weights)],
    )


@animal_router.post("", response_model=WeightResponse, status_code=status.HTTP_201_CREATED)
async def create_animal_weight(
    animal_id: UUID,
    payload: WeightCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    if not context.role.can_record_weights():
        raise PermissionDenied("Role not allowed to record weights")
    await _animal_or_404(uow, context.tenant_id, animal_id)
    w = AnimalWeight.create(
        context.tenant_id,
        animal_id,
        payload.date,
        payload.weight_kg,
        method=payload.method,
        notes=payload.notes,
        recorded_by=context.user_id,
    )
    created = await uow.animal_weights.add(w)
    await uow.commit()
    return to_response(created)


@animal_router.put("/{weight_id}", response_model=WeightResponse)
async def update_animal_weight(
    animal_id: UUID,
    weight_id: UUID,
    payload: WeightUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    if not context.role.can_record_weights():
        raise PermissionDenied("Role not allowed to edit weights")
    w = await _weight_or_404(uow, context.tenant_id, animal_id, weight_id)
    sent = payload.model_fields_set
    for f in ("date", "weight_kg", "method"):
        if f in sent and getattr(payload, f) is not None:
            setattr(w, f, getattr(payload, f))
    if "notes" in sent:
        w.notes = payload.notes
    w.bump_version()
    updated = await uow.animal_weights.update(w)
    await uow.commit()
    return to_response(updated)


@animal_router.delete("/{weight_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_animal_weight(
    animal_id: UUID,
    weight_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    if not context.role.can_update():
        raise PermissionDenied("Role not allowed to delete weights")
    w = await _weight_or_404(uow, context.tenant_id, animal_id, weight_id)
    w.deleted_at = datetime.now(UTC)
    w.bump_version()
    await uow.animal_weights.update(w)
    await uow.commit()


@router.get("", response_model=HerdWeightsResponse)
async def herd_weights(
    animal_ids: str | None = Query(None, description="CSV of animal ids (default: all weighed)"),
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Last weight and daily gain of each weighed animal (or of `animal_ids`)."""
    ids = None
    if animal_ids:
        try:
            ids = [UUID(x.strip()) for x in animal_ids.split(",") if x.strip()]
        except ValueError as exc:
            raise ValidationError(
                "animal_ids debe ser una lista de ids separados por coma",
                details={"field": "animal_ids"},
            ) from exc
    stats = stats_by_animal(await uow.animal_weights.list(context.tenant_id, animal_ids=ids))
    animals = await uow.animals.get_many(context.tenant_id, stats.keys()) if stats else {}
    items = [
        HerdWeightItem(
            animal=WeightAnimal(id=a.id, tag=a.tag, name=a.name),
            gain=gain(stats[aid]),
        )
        for aid, a in sorted(animals.items(), key=lambda kv: kv[1].tag)
    ]
    return HerdWeightsResponse(total=len(items), items=items)
