"""Milk quality payment: per-liter adjustment of a delivery, computed live.

A buyer may have `quality_rules` (validated by `QualityRules`). For a delivery
with quality results, the adjustment per liter is the sum of:

- fat: whole tenths of a point above (+) or below (-) `fat_base_pct`, times
  `fat_bonus_per_tenth` (e.g. base 3.5, bonus 0.002: 3.78 % -> +2 tenths ->
  +0.004 $/L; 3.31 % -> -1 tenth -> -0.002 $/L). Partial tenths are dropped
  (truncated toward zero).
- protein: the same with `protein_base_pct` / `protein_bonus_per_tenth`.
- SCC (thousands/mL): the first tier, by ascending `max`, with scc <= max
  gives its `adjustment_per_liter` (a tier with `max: null` has no upper
  limit). Above every tier: no adjustment.
- UFC (bacteria, thousands/mL): the same with `ufc_tiers`.

A missing result or a missing rule adds nothing. The delivery's total
adjustment = adjustment per liter x liters (rounded to cents), and
`amount_with_quality` = amount + that. Nothing is stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

ZERO = Decimal("0")


class QualityTier(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max: int | None = Field(default=None, ge=0)  # inclusive; null = no upper limit
    adjustment_per_liter: float = Field(ge=-10, le=10)


class QualityRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fat_base_pct: float | None = Field(default=None, ge=0, le=20)
    fat_bonus_per_tenth: float | None = Field(default=None, ge=-1, le=1)
    protein_base_pct: float | None = Field(default=None, ge=0, le=20)
    protein_bonus_per_tenth: float | None = Field(default=None, ge=-1, le=1)
    scc_tiers: list[QualityTier] = Field(default_factory=list, max_length=20)
    ufc_tiers: list[QualityTier] = Field(default_factory=list, max_length=20)

    @field_validator("scc_tiers", "ufc_tiers")
    @classmethod
    def _sorted_unique(cls, tiers: list[QualityTier]) -> list[QualityTier]:
        bounded = [t.max for t in tiers if t.max is not None]
        if len(bounded) != len(set(bounded)):
            raise ValueError("tiers must have distinct max values")
        if sum(1 for t in tiers if t.max is None) > 1:
            raise ValueError("only one tier may have no max")
        return sorted(tiers, key=lambda t: (t.max is None, t.max or 0))


def parse_rules(raw: dict[str, Any] | None) -> QualityRules | None:
    if not raw:
        return None
    return QualityRules.model_validate(raw)


@dataclass(slots=True)
class QualityAdjustment:
    fat: Decimal = ZERO
    protein: Decimal = ZERO
    scc: Decimal = ZERO
    ufc: Decimal = ZERO

    @property
    def per_liter(self) -> Decimal:
        return self.fat + self.protein + self.scc + self.ufc


def _d(x) -> Decimal:
    return Decimal(str(x))


def _tenths(value, base) -> Decimal:
    return ((_d(value) - _d(base)) * 10).quantize(Decimal("1"), rounding=ROUND_DOWN)


def _tier(value: int, tiers: list[QualityTier]) -> Decimal:
    for t in tiers:
        if t.max is None or value <= t.max:
            return _d(t.adjustment_per_liter)
    return ZERO


def quality_adjustment(
    rules: QualityRules | None,
    *,
    fat_pct: Decimal | None = None,
    protein_pct: Decimal | None = None,
    scc: int | None = None,
    bacteria_ufc: int | None = None,
) -> QualityAdjustment:
    adj = QualityAdjustment()
    if rules is None:
        return adj
    if fat_pct is not None and rules.fat_base_pct is not None and rules.fat_bonus_per_tenth:
        adj.fat = _tenths(fat_pct, rules.fat_base_pct) * _d(rules.fat_bonus_per_tenth)
    if (
        protein_pct is not None
        and rules.protein_base_pct is not None
        and rules.protein_bonus_per_tenth
    ):
        adj.protein = _tenths(protein_pct, rules.protein_base_pct) * _d(
            rules.protein_bonus_per_tenth
        )
    if scc is not None and rules.scc_tiers:
        adj.scc = _tier(scc, rules.scc_tiers)
    if bacteria_ufc is not None and rules.ufc_tiers:
        adj.ufc = _tier(bacteria_ufc, rules.ufc_tiers)
    return adj


def _cents(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(slots=True)
class DeliveryQuality:
    detail: QualityAdjustment
    per_liter: Decimal
    total: Decimal
    amount_with_quality: Decimal


def delivery_quality(delivery, rules: QualityRules | None) -> DeliveryQuality:
    detail = quality_adjustment(
        rules,
        fat_pct=getattr(delivery, "fat_pct", None),
        protein_pct=getattr(delivery, "protein_pct", None),
        scc=getattr(delivery, "scc", None),
        bacteria_ufc=getattr(delivery, "bacteria_ufc", None),
    )
    per_liter = detail.per_liter.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    total = _cents(per_liter * Decimal(str(delivery.volume_l)))
    return DeliveryQuality(
        detail=detail,
        per_liter=per_liter,
        total=total,
        amount_with_quality=_cents(Decimal(str(delivery.amount)) + total),
    )


def rules_by_buyer(buyers) -> dict:
    """{buyer_id: QualityRules | None}; invalid stored rules are ignored."""
    out = {}
    for b in buyers:
        try:
            out[b.id] = parse_rules(getattr(b, "quality_rules", None))
        except ValueError:
            out[b.id] = None
    return out


def quality_total(deliveries, rules: dict) -> Decimal:
    """Sum of the quality adjustments of `deliveries` ($)."""
    return sum((delivery_quality(d, rules.get(d.buyer_id)).total for d in deliveries), Decimal("0"))
