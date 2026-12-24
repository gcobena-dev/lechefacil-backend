"""Animal weighings and live daily gain."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from src.application.errors import NotFound, PermissionDenied, ValidationError
from src.application.services.growth import farm_profile, growth_by_animal, weaning_info
from src.application.services.herd_status import load_herd_status
from src.application.services.weights import WeightStats, stats_by_animal, weight_stats
from src.domain.models.animal_status import INACTIVE_STATUS_CODES
from src.domain.models.animal_weight import AnimalWeight
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.weights import (
    AnimalWeightsResponse,
    BulkWeightCreate,
    BulkWeightResponse,
    GrowthAnimal,
    GrowthItem,
    GrowthResponse,
    GrowthSettingsOut,
    HerdWeightItem,
    HerdWeightsResponse,
    ProjectionOut,
    WeaningOut,
    WeightAnimal,
    WeightCreate,
    WeightGain,
    WeightResponse,
    WeightUpdate,
)
from src.utils.datetime_tz import local_today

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


def projection_out(p, target_kg: float | None) -> ProjectionOut:
    return ProjectionOut(
        target_kg=target_kg,
        days_to_target=p.days_to_target,
        projected_date=p.projected_date,
        ready_for_sale=p.ready_for_sale,
        not_gaining=p.not_gaining,
    )


async def _herd(uow, tenant_id) -> list:
    """Animals still in the herd (not sold, dead or culled)."""
    statuses = await uow.animal_statuses.list_for_tenant(tenant_id)
    inactive = {s.id for s in statuses if s.code in INACTIVE_STATUS_CODES}
    animals = await uow.animals.list(tenant_id, is_active=True)
    return [a for a in animals if a.disposition_at is None and a.status_id not in inactive]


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
    """Weights of an animal, with its daily gain and projection."""
    animal = await _animal_or_404(uow, context.tenant_id, animal_id)
    weights = await uow.animal_weights.list(context.tenant_id, animal_ids=[animal_id])
    today = local_today()
    herd = await load_herd_status(uow, context.tenant_id, [animal], today)
    g = (await growth_by_animal(uow, context.tenant_id, [animal], today, herd))[animal_id]
    weanings = [
        e
        for e in await uow.animal_events.list_by_type(context.tenant_id, "WEANING")
        if e.animal_id == animal_id and e.voided_at is None
    ]
    w = weaning_info(weanings[-1] if weanings else None, animal, weights)
    return AnimalWeightsResponse(
        animal_id=animal_id,
        gain=gain(weight_stats(weights)),
        items=[to_response(x) for x in reversed(weights)],
        category=g.category,
        projection=projection_out(g.projection, g.target_kg),
        weaning=WeaningOut(**{f: getattr(w, f) for f in WeaningOut.model_fields}) if w else None,
    )


@animal_router.post("", response_model=WeightResponse, status_code=status.HTTP_201_CREATED)
async def create_animal_weight(
    animal_id: UUID,
    payload: WeightCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Record a weight (all roles)."""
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


async def _refuse_if_trade_weight(uow, tenant_id: UUID, animal_id: UUID, weight_id: UUID) -> None:
    """The weight of a purchase or sale is part of its money: it changes there.

    Edited here, the trade would keep pricing the old kilos.
    """
    lines = await uow.livestock_trades.list_lines(tenant_id, animal_ids=[animal_id])
    line = next((x for x in lines if x.weight_id == weight_id), None)
    if line is not None:
        raise ValidationError(
            "Este peso es de una compra o venta: cámbielo en Finanzas → Compras y ventas",
            details={"trade_id": str(line.trade_id)},
        )


@animal_router.put("/{weight_id}", response_model=WeightResponse)
async def update_animal_weight(
    animal_id: UUID,
    weight_id: UUID,
    payload: WeightUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a weight (all roles)."""
    if not context.role.can_record_weights():
        raise PermissionDenied("Role not allowed to edit weights")
    w = await _weight_or_404(uow, context.tenant_id, animal_id, weight_id)
    sent = payload.model_fields_set
    # Only a real change counts: the edit form sends every field back
    if any(
        f in sent and getattr(payload, f) is not None and getattr(payload, f) != getattr(w, f)
        for f in ("date", "weight_kg")
    ):
        await _refuse_if_trade_weight(uow, context.tenant_id, animal_id, weight_id)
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
    """Delete a weight (ADMIN, MANAGER)."""
    if not context.role.can_update():
        raise PermissionDenied("Role not allowed to delete weights")
    w = await _weight_or_404(uow, context.tenant_id, animal_id, weight_id)
    await _refuse_if_trade_weight(uow, context.tenant_id, animal_id, weight_id)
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


@router.get("/growth", response_model=GrowthResponse)
async def herd_growth(
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Every animal in the herd with its category, last weight, daily gain and
    projection to the farm's sale weight (all computed live)."""
    today = local_today()
    animals = await _herd(uow, context.tenant_id)
    herd = await load_herd_status(uow, context.tenant_id, animals, today)
    growth = await growth_by_animal(uow, context.tenant_id, animals, today, herd)
    profile = await farm_profile(uow, context.tenant_id)
    items = []
    for a in sorted(animals, key=lambda x: x.tag):
        g = growth[a.id]
        st = g.stats or weight_stats([])
        items.append(
            GrowthItem(
                animal=GrowthAnimal(
                    id=a.id,
                    tag=a.tag,
                    name=a.name,
                    sex=a.sex,
                    birth_date=a.birth_date,
                    lot=a.lot,
                    lot_id=a.current_lot_id,
                    category=g.category,
                    purpose=g.purpose,
                ),
                gain=gain(st),
                projection=projection_out(g.projection, g.target_kg),
            )
        )
    return GrowthResponse(
        settings=GrowthSettingsOut(
            target_sale_weight_kg=profile.target_sale_weight_kg,
            min_adg_kg_day=profile.min_adg_kg_day,
        ),
        items=items,
    )


@router.post("/bulk", response_model=BulkWeightResponse, status_code=status.HTTP_201_CREATED)
async def bulk_weights(
    payload: BulkWeightCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """One weighing per animal on the same day (a lot passing the scale)."""
    if not context.role.can_record_weights():
        raise PermissionDenied("Role not allowed to record weights")
    ids = [i.animal_id for i in payload.items]
    if len(set(ids)) != len(ids):
        raise ValidationError("Un animal aparece dos veces en el pesaje")
    found = await uow.animals.get_many(context.tenant_id, ids)
    missing = [str(i) for i in ids if i not in found]
    if missing:
        raise ValidationError("Algunos animales no existen", details={"invalid_animals": missing})
    created = []
    for item in payload.items:
        w = AnimalWeight.create(
            context.tenant_id,
            item.animal_id,
            payload.date,
            item.weight_kg,
            method=payload.method,
            notes=item.notes,
            recorded_by=context.user_id,
        )
        created.append(await uow.animal_weights.add(w))
    await uow.commit()
    return BulkWeightResponse(created=len(created), items=[to_response(w) for w in created])
