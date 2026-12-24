"""Reference prices of live cattle (precios del ganado), to value the herd."""

from __future__ import annotations

from datetime import date as DtDate
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field, model_validator

from src.application.errors import NotFound, PermissionDenied
from src.domain.models.livestock_price import LivestockPrice
from src.infrastructure.auth.context import AuthContext
from src.interfaces.http.deps import get_auth_context, get_uow

router = APIRouter(prefix="/livestock-prices", tags=["livestock-prices"])

PriceCategory = Literal["TERNERO", "TERNERA", "TORETE", "NOVILLO", "TORO", "VACONA", "VACA"]


class PriceIn(BaseModel):
    date: DtDate
    #: None: every category without a price of its own
    category: PriceCategory | None = None
    price_per_kg: Decimal | None = Field(default=None, gt=0, le=100)
    price_per_head: Decimal | None = Field(default=None, gt=0, le=100_000)
    notes: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def some_price(self):
        if self.price_per_kg is None and self.price_per_head is None:
            raise ValueError("Indique el precio por kg o por cabeza")
        return self


class PriceOut(BaseModel):
    id: UUID
    date: DtDate
    category: str | None
    price_per_kg: float | None
    price_per_head: float | None
    notes: str | None
    created_at: datetime


def _out(p: LivestockPrice) -> PriceOut:
    return PriceOut(
        id=p.id,
        date=p.date,
        category=p.category,
        price_per_kg=float(p.price_per_kg) if p.price_per_kg is not None else None,
        price_per_head=float(p.price_per_head) if p.price_per_head is not None else None,
        notes=p.notes,
        created_at=p.created_at,
    )


def _check(context: AuthContext) -> None:
    if not context.role.can_manage_costs():
        raise PermissionDenied("Role not allowed to manage cattle prices")


@router.get("", response_model=list[PriceOut])
async def list_prices(context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)):
    """Reference prices of live animals (ADMIN)."""
    _check(context)
    return [_out(p) for p in await uow.livestock_prices.list(context.tenant_id)]


@router.post("", response_model=PriceOut, status_code=status.HTTP_201_CREATED)
async def create_price(
    payload: PriceIn, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Add a reference price (ADMIN)."""
    _check(context)
    p = await uow.livestock_prices.add(
        LivestockPrice.create(
            context.tenant_id,
            payload.date,
            category=payload.category,
            price_per_kg=payload.price_per_kg,
            price_per_head=payload.price_per_head,
            notes=payload.notes,
            recorded_by=context.user_id,
        )
    )
    await uow.commit()
    return _out(p)


@router.delete("/{price_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_price(
    price_id: UUID, context: AuthContext = Depends(get_auth_context), uow=Depends(get_uow)
):
    """Delete a reference price (ADMIN)."""
    _check(context)
    if not await uow.livestock_prices.delete(context.tenant_id, price_id):
        raise NotFound("Price not found")
    await uow.commit()
