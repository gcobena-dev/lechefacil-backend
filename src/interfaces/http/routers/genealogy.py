"""Offspring and ancestry of an animal or a catalog bull, and linking offspring."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, status

from src.application.errors import PermissionDenied
from src.application.services import genealogy, progeny, progeny_metrics
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.genealogy import (
    AncestryResponse,
    DaughterProduction,
    LinkOffspringRequest,
    LinkOffspringResponse,
    OffspringItem,
    OffspringResponse,
    OffspringSummary,
    ParentRefResponse,
    ProgenyMetric,
    ProgenyMetricsResponse,
    ProgenyProductionResponse,
    SiblingItem,
    SiblingsResponse,
    SireMilk,
    SireReportRow,
    SiresReportResponse,
    SkippedChild,
)
from src.interfaces.middleware.auth_middleware import AuthContext
from src.utils.datetime_tz import local_today

router = APIRouter(tags=["genealogy"])


def _can_edit(context: AuthContext) -> None:
    if not context.role.can_update():
        raise PermissionDenied("Role not allowed to update animals")


def _item(o: genealogy.Offspring) -> dict:
    return dict(
        id=o.animal.id,
        tag=o.animal.tag,
        name=o.animal.name,
        sex=o.animal.sex,
        birth_date=o.animal.birth_date,
        status_code=o.status_code,
        status=o.status_name,
        via=o.via,
        other_parent=(
            ParentRefResponse(
                kind=o.other_parent.kind, id=o.other_parent.id, label=o.other_parent.label
            )
            if o.other_parent
            else None
        ),
        children=o.children,
    )


def _response(result: genealogy.OffspringResult) -> OffspringResponse:
    return OffspringResponse(
        summary=OffspringSummary(**result.summary),
        items=[OffspringItem(**_item(o)) for o in result.items],
    )


async def _production(uow, tenant_id, **parent) -> ProgenyProductionResponse:
    today = local_today()
    result, animals, start = await genealogy.progeny_production(uow, tenant_id, today, **parent)
    return ProgenyProductionResponse(
        date_from=start,
        date_to=today,
        daughters_with_data=result.daughters_with_data,
        avg_liters=result.avg_liters,
        expected_liters=result.expected_liters,
        index=result.index,
        low_confidence=result.low_confidence,
        herd_avg_liters=result.herd_avg_liters,
        min_milking_days=progeny.MIN_DAUGHTER_DAYS,
        daughters=[
            DaughterProduction(
                id=d.animal_id,
                tag=animals[d.animal_id].tag,
                name=animals[d.animal_id].name,
                milking_days=d.milking_days,
                avg_liters=d.avg_liters,
                expected_liters=d.expected_liters,
                index=d.index,
                last_dim=d.last_dim,
                first_lactation=d.lactation_number == 1,
            )
            for d in result.daughters
        ],
    )


def _link_response(result: genealogy.LinkResult) -> LinkOffspringResponse:
    return LinkOffspringResponse(
        linked=len(result.linked),
        skipped=[SkippedChild(animal_id=a, reason=r) for a, r in result.skipped],
    )


@router.get("/animals/{animal_id}/offspring", response_model=OffspringResponse)
async def animal_offspring(
    animal_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Offspring of an animal."""
    return _response(await genealogy.offspring(uow, context.tenant_id, animal_id=animal_id))


@router.get("/animals/{animal_id}/siblings", response_model=SiblingsResponse)
async def animal_siblings(
    animal_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Siblings of an animal."""
    items = await genealogy.siblings(uow, context.tenant_id, animal_id)
    return SiblingsResponse(
        items=[SiblingItem(**_item(s.offspring), relation=s.relation) for s in items]
    )


@router.get("/animals/{animal_id}/offspring/production", response_model=ProgenyProductionResponse)
async def animal_progeny_production(
    animal_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Milk production of an animal's daughters."""
    return await _production(uow, context.tenant_id, animal_id=animal_id)


@router.get(
    "/reproduction/sires/{sire_id}/offspring/production",
    response_model=ProgenyProductionResponse,
)
async def sire_progeny_production(
    sire_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Milk production of a sire's daughters."""
    return await _production(uow, context.tenant_id, sire_catalog_id=sire_id)


def _metric(m) -> ProgenyMetric:
    return ProgenyMetric(
        key=m.key,
        group=m.group,
        better=m.better,
        value=m.value,
        n=m.n,
        herd_value=m.herd_value,
        herd_n=m.herd_n,
        low_confidence=m.low_confidence,
        detail=m.detail,
    )


async def _metrics(uow, tenant_id, **parent) -> ProgenyMetricsResponse:
    metrics = await genealogy.progeny_metrics(uow, tenant_id, local_today(), **parent)
    return ProgenyMetricsResponse(metrics=[_metric(m) for m in metrics])


@router.get("/reproduction/sires/daughters-report", response_model=SiresReportResponse)
async def sires_daughters_report(
    context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Every bull side by side: his services and how his daughters do on this farm."""
    rows, herd = await genealogy.sires_report(uow, context.tenant_id, local_today())
    return SiresReportResponse(
        min_n=progeny_metrics.MIN_N,
        herd=[_metric(m) for m in herd],
        rows=[
            SireReportRow(
                label=r.label,
                sire_catalog_id=r.sire_catalog_id,
                animal_id=r.animal_id,
                offspring=r.offspring,
                daughters=r.daughters,
                milk=(
                    SireMilk(
                        daughters_with_data=r.milk.daughters_with_data,
                        avg_liters=r.milk.avg_liters,
                        expected_liters=r.milk.expected_liters,
                        index=r.milk.index,
                        low_confidence=r.milk.daughters_with_data < progeny_metrics.MIN_N,
                    )
                    if r.milk and r.milk.daughters_with_data
                    else None
                ),
                metrics=[_metric(m) for m in r.metrics],
            )
            for r in rows
        ],
    )


@router.get("/animals/{animal_id}/offspring/metrics", response_model=ProgenyMetricsResponse)
async def animal_progeny_metrics(
    animal_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Summary figures of an animal's offspring."""
    return await _metrics(uow, context.tenant_id, animal_id=animal_id)


@router.get(
    "/reproduction/sires/{sire_id}/offspring/metrics", response_model=ProgenyMetricsResponse
)
async def sire_progeny_metrics(
    sire_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Summary figures of a sire's offspring."""
    return await _metrics(uow, context.tenant_id, sire_catalog_id=sire_id)


@router.get("/animals/{animal_id}/ancestry", response_model=AncestryResponse)
async def animal_ancestry(
    animal_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Ancestors of an animal."""
    return AncestryResponse(**await genealogy.ancestry(uow, context.tenant_id, animal_id))


@router.post("/animals/{animal_id}/offspring", response_model=LinkOffspringResponse)
async def link_animal_offspring(
    animal_id: UUID,
    payload: LinkOffspringRequest,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Make existing animals offspring of this one: dam if female, sire if male."""
    _can_edit(context)
    result = await genealogy.link_offspring(
        uow, context.tenant_id, payload.animal_ids, animal_id=animal_id
    )
    await uow.commit()
    return _link_response(result)


@router.delete("/animals/{animal_id}/offspring/{child_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unlink_animal_offspring(
    animal_id: UUID,
    child_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Unlink an offspring from its parent (ADMIN, MANAGER)."""
    _can_edit(context)
    await genealogy.unlink_offspring(uow, context.tenant_id, child_id, animal_id=animal_id)
    await uow.commit()


@router.get("/reproduction/sires/{sire_id}/offspring", response_model=OffspringResponse)
async def sire_offspring(
    sire_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Offspring of a sire of the catalog."""
    return _response(await genealogy.offspring(uow, context.tenant_id, sire_catalog_id=sire_id))


@router.post("/reproduction/sires/{sire_id}/offspring", response_model=LinkOffspringResponse)
async def link_sire_offspring(
    sire_id: UUID,
    payload: LinkOffspringRequest,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Link an animal as offspring of a sire (ADMIN, MANAGER)."""
    _can_edit(context)
    result = await genealogy.link_offspring(
        uow, context.tenant_id, payload.animal_ids, sire_catalog_id=sire_id
    )
    await uow.commit()
    return _link_response(result)


@router.delete(
    "/reproduction/sires/{sire_id}/offspring/{child_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def unlink_sire_offspring(
    sire_id: UUID,
    child_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Unlink an offspring from a sire (ADMIN, MANAGER)."""
    _can_edit(context)
    await genealogy.unlink_offspring(uow, context.tenant_id, child_id, sire_catalog_id=sire_id)
    await uow.commit()
