"""Potreraje: grazing contracts and the animals out on them (ADMIN)."""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, status

from src.application.errors import NotFound, PermissionDenied, ValidationError
from src.application.services.grazing import accrue_contract, open_heads
from src.domain.models.grazing import GrazingContract, GrazingStay
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow
from src.interfaces.http.schemas.grazing import (
    GrazingContractCreate,
    GrazingContractResponse,
    GrazingContractUpdate,
    GrazingStayResponse,
    GrazingStaysAdd,
    GrazingStaysAddResponse,
    GrazingStaysExit,
)
from src.utils.datetime_tz import local_today

router = APIRouter(prefix="/grazing-contracts", tags=["costs"])
CENT = Decimal("0.01")


def _check(context: AuthContext) -> None:
    if not context.role.can_manage_costs():
        raise PermissionDenied("Role not allowed to manage farm costs")


def _validate(contract: GrazingContract) -> None:
    if contract.end_date is not None and contract.end_date < contract.start_date:
        raise ValidationError("La fecha de fin no puede ser antes del inicio")
    if contract.kind == "PER_HEAD" and not contract.rate_per_head:
        raise ValidationError("Falta el precio por animal al mes")
    if contract.kind == "LEASE" and (not contract.total_amount or contract.end_date is None):
        raise ValidationError("El arriendo necesita el valor total y la fecha de fin")


def _months_between(start: date, end: date) -> int:
    """Months of a lease period, rounded (at least 1): 2026-01-01..2028-12-31 is 36."""
    days = (end - start).days + 1
    return max(round(days / 30.4375), 1)


def to_response(contract: GrazingContract, stays: list[GrazingStay]) -> GrazingContractResponse:
    today = local_today()
    first = today.replace(day=1)
    last = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    this_month = sum(accrue_contract(contract, stays, first, last).values(), Decimal("0"))
    active = contract.start_date <= today and (
        contract.end_date is None or contract.end_date >= today
    )
    monthly = None
    if contract.kind == "LEASE" and contract.total_amount and contract.end_date:
        months = _months_between(contract.start_date, contract.end_date)
        monthly = (Decimal(str(contract.total_amount)) / months).quantize(CENT)
    return GrazingContractResponse(
        id=contract.id,
        kind=contract.kind,
        name=contract.name,
        start_date=contract.start_date,
        end_date=contract.end_date,
        rate_per_head=contract.rate_per_head,
        total_amount=contract.total_amount,
        notes=contract.notes,
        active=active,
        heads_today=open_heads(stays, contract.id, today) if contract.kind == "PER_HEAD" else 0,
        cost_this_month=this_month.quantize(CENT),
        monthly_lease=monthly,
        created_at=contract.created_at,
        updated_at=contract.updated_at,
        version=contract.version,
    )


async def _get(uow, tenant_id: UUID, contract_id: UUID) -> GrazingContract:
    contract = await uow.grazing.get_contract(tenant_id, contract_id)
    if not contract:
        raise NotFound("Contrato de potreraje no encontrado")
    return contract


@router.get("", response_model=list[GrazingContractResponse])
async def list_contracts(context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)):
    """Grazing contracts (ADMIN)."""
    _check(context)
    contracts = await uow.grazing.list_contracts(context.tenant_id)
    stays = await uow.grazing.list_stays(context.tenant_id, [c.id for c in contracts])
    return [to_response(c, stays) for c in contracts]


@router.post("", response_model=GrazingContractResponse, status_code=status.HTTP_201_CREATED)
async def create_contract(
    payload: GrazingContractCreate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Create a grazing contract (ADMIN)."""
    _check(context)
    per_head = payload.kind == "PER_HEAD"
    contract = GrazingContract.create(
        context.tenant_id,
        payload.kind,
        payload.name.strip(),
        payload.start_date,
        end_date=payload.end_date,
        rate_per_head=payload.rate_per_head.quantize(CENT)
        if per_head and payload.rate_per_head
        else None,
        total_amount=(
            payload.total_amount.quantize(CENT) if not per_head and payload.total_amount else None
        ),
        notes=payload.notes,
        recorded_by=context.user_id,
    )
    _validate(contract)
    created = await uow.grazing.add_contract(contract)
    await uow.commit()
    return to_response(created, [])


@router.put("/{contract_id}", response_model=GrazingContractResponse)
async def update_contract(
    contract_id: UUID,
    payload: GrazingContractUpdate,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Edit a grazing contract (ADMIN)."""
    _check(context)
    contract = await _get(uow, context.tenant_id, contract_id)
    sent = payload.model_fields_set
    for f in ("name", "start_date", "rate_per_head", "total_amount"):
        if f in sent and getattr(payload, f) is not None:
            setattr(contract, f, getattr(payload, f))
    for f in ("end_date", "notes"):
        if f in sent:
            setattr(contract, f, getattr(payload, f))
    if contract.kind == "PER_HEAD":
        contract.total_amount = None
    else:
        contract.rate_per_head = None
    _validate(contract)
    contract.bump_version()
    updated = await uow.grazing.update_contract(contract)
    await uow.commit()
    stays = await uow.grazing.list_stays(context.tenant_id, [contract.id])
    return to_response(updated, stays)


@router.delete("/{contract_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_contract(
    contract_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Delete a grazing contract (ADMIN)."""
    _check(context)
    contract = await _get(uow, context.tenant_id, contract_id)
    now = datetime.now(UTC)
    for stay in await uow.grazing.list_stays(context.tenant_id, [contract.id]):
        stay.deleted_at = now
        stay.updated_at = now
        await uow.grazing.update_stay(stay)
    contract.deleted_at = now
    contract.bump_version()
    await uow.grazing.update_contract(contract)
    await uow.commit()


@router.get("/{contract_id}/animals", response_model=list[GrazingStayResponse])
async def list_stays(
    contract_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Animals of a contract and their days on it (ADMIN)."""
    _check(context)
    await _get(uow, context.tenant_id, contract_id)
    stays = await uow.grazing.list_stays(context.tenant_id, [contract_id])
    animals = await uow.animals.get_many(context.tenant_id, {s.animal_id for s in stays})
    out = []
    for s in stays:
        a = animals.get(s.animal_id)
        out.append(
            GrazingStayResponse(
                id=s.id,
                animal_id=s.animal_id,
                tag=a.tag if a else None,
                name=a.name if a else None,
                start_date=s.start_date,
                end_date=s.end_date,
            )
        )
    # Still there first, then by tag
    out.sort(key=lambda r: (r.end_date is not None, r.tag or ""))
    return out


@router.post("/{contract_id}/animals", response_model=GrazingStaysAddResponse)
async def add_stays(
    contract_id: UUID,
    payload: GrazingStaysAdd,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Animals picked by hand plus, with `lot_id`, every active animal now in that lot.
    An animal already on this pasture (open stay) is skipped."""
    _check(context)
    contract = await _get(uow, context.tenant_id, contract_id)
    if contract.kind != "PER_HEAD":
        raise ValidationError("Solo el potreraje por animal lleva animales")
    if payload.start_date < contract.start_date or (
        contract.end_date is not None and payload.start_date > contract.end_date
    ):
        raise ValidationError("La fecha de entrada está fuera del contrato")
    ids = set(payload.animal_ids)
    if payload.lot_id is not None:
        if not await uow.lots.get(context.tenant_id, payload.lot_id):
            raise NotFound("Lot not found")
        in_lot = await uow.animals.list(context.tenant_id, lot_ids=[payload.lot_id], is_active=True)
        ids |= {a.id for a in in_lot}
    if not ids:
        raise ValidationError("Elige al menos un animal o un lote")
    found = await uow.animals.get_many(context.tenant_id, ids)
    missing = ids - set(found)
    if missing:
        raise NotFound(f"{len(missing)} animal(es) no encontrados")
    open_now = {
        s.animal_id
        for s in await uow.grazing.list_stays(context.tenant_id, [contract.id])
        if s.end_date is None
    }
    new = [
        GrazingStay.create(context.tenant_id, contract.id, aid, payload.start_date)
        for aid in sorted(ids - open_now, key=str)
    ]
    if new:
        await uow.grazing.add_stays(new)
        await uow.commit()
    return GrazingStaysAddResponse(added=len(new), already_there=len(ids & open_now))


@router.post("/{contract_id}/animals/exit", status_code=status.HTTP_204_NO_CONTENT)
async def exit_stays(
    contract_id: UUID,
    payload: GrazingStaysExit,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Take animals off the pasture on `end_date` (their last day there)."""
    _check(context)
    await _get(uow, context.tenant_id, contract_id)
    stays = {s.id: s for s in await uow.grazing.list_stays(context.tenant_id, [contract_id])}
    wanted = set(payload.stay_ids)
    if wanted - set(stays):
        raise NotFound("Algún animal no está en este potrero")
    now = datetime.now(UTC)
    for sid in wanted:
        stay = stays[sid]
        if payload.end_date < stay.start_date:
            raise ValidationError("La fecha de salida es antes de la entrada")
        stay.end_date = payload.end_date
        stay.updated_at = now
        await uow.grazing.update_stay(stay)
    await uow.commit()


@router.delete("/{contract_id}/animals/{stay_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_stay(
    contract_id: UUID,
    stay_id: UUID,
    context: AuthContext = Depends(get_auth_context),
    uow=Depends(get_uow),
):
    """Remove a stay recorded by mistake (it no longer counts at all)."""
    _check(context)
    await _get(uow, context.tenant_id, contract_id)
    stays = {s.id: s for s in await uow.grazing.list_stays(context.tenant_id, [contract_id])}
    stay = stays.get(stay_id)
    if not stay:
        raise NotFound("Animal no encontrado en este potrero")
    stay.deleted_at = datetime.now(UTC)
    stay.updated_at = stay.deleted_at
    await uow.grazing.update_stay(stay)
    await uow.commit()
