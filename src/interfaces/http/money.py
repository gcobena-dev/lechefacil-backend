"""The farm's money is for its admins: every other role gets the same answer
with the prices and amounts left empty (never a 0, which would read as a fact).
"""

from __future__ import annotations

from typing import TypeVar

from src.domain.value_objects.role import Role

T = TypeVar("T")

#: Money fields of the milk, lactation, semen, buyer and settings responses.
MONEY_FIELDS = (
    "price_snapshot",
    "amount",
    "quality_adjustment_per_liter",
    "quality_adjustment_total",
    "amount_with_quality",
    "quality_adjustment_detail",
    "delivered_amount",
    "quality_adjustment",
    "delivered_amount_with_quality",
    "total_amount",
    "cost_per_straw",
    "quality_rules",
    "default_price_per_l",
)


def hide_money(response: T, role: Role) -> T:
    """Empty the money fields of a response model unless the role may see them."""
    if not role.can_see_money():
        for name in MONEY_FIELDS:
            if name in type(response).model_fields:
                setattr(response, name, None)
    return response


def hide_event_price(response: T, role: Role) -> T:
    """An animal event without the sale price typed in its `data`."""
    data = getattr(response, "data", None)
    if data and "price" in data and not role.can_see_money():
        response.data = {k: v for k, v in data.items() if k != "price"}
    return response


def hide_health_cost(response: T, role: Role) -> T:
    """A health record without its cost, for roles that do not record health."""
    if not role.can_write_health():
        response.cost = None
    return response
