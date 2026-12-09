"""Potreraje cost per month, accrued live by days.

- PER_HEAD: every day an animal is on the pasture costs rate / days of that
  month. An animal that arrives on the 16th of a 30-day month pays half.
- LEASE: the total is spread evenly over every day of the period
  (start..end, both included); each month gets its days' share.

Only the days inside [date_from, date_to] count, so a report that starts mid
month gets that part of the month.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from src.domain.models.grazing import GRAZING_CATEGORY, GrazingContract, GrazingStay

ZERO = Decimal("0")


def _month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _days_in_month(d: date) -> int:
    return calendar.monthrange(d.year, d.month)[1]


def _overlap(a_from: date, a_to: date, b_from: date, b_to: date) -> tuple[date, date] | None:
    start, end = max(a_from, b_from), min(a_to, b_to)
    return (start, end) if start <= end else None


def _month_chunks(start: date, end: date) -> Iterable[tuple[date, date]]:
    """[start, end] cut at month boundaries."""
    cur = start
    while cur <= end:
        last = date(cur.year, cur.month, _days_in_month(cur))
        chunk_end = min(last, end)
        yield cur, chunk_end
        cur = chunk_end + timedelta(days=1)


def accrue_contract(
    contract: GrazingContract,
    stays: Iterable[GrazingStay],
    date_from: date,
    date_to: date,
) -> dict[str, Decimal]:
    """{"2026-10": amount, ...} for the months of [date_from, date_to] with cost."""
    out: dict[str, Decimal] = {}
    if contract.deleted_at is not None:
        return out
    contract_end = contract.end_date or date_to
    window = _overlap(contract.start_date, contract_end, date_from, date_to)
    if window is None:
        return out

    if contract.kind == "LEASE":
        if not contract.total_amount or contract.end_date is None:
            return out
        total_days = (contract.end_date - contract.start_date).days + 1
        daily = Decimal(str(contract.total_amount)) / total_days
        for start, end in _month_chunks(*window):
            key = _month_key(start)
            out[key] = out.get(key, ZERO) + daily * ((end - start).days + 1)
        return out

    rate = Decimal(str(contract.rate_per_head or 0))
    if rate <= 0:
        return out
    for stay in stays:
        if stay.deleted_at is not None or stay.contract_id != contract.id:
            continue
        span = _overlap(stay.start_date, stay.end_date or window[1], *window)
        if span is None:
            continue
        for start, end in _month_chunks(*span):
            key = _month_key(start)
            share = rate * ((end - start).days + 1) / _days_in_month(start)
            out[key] = out.get(key, ZERO) + share
    return out


@dataclass(slots=True)
class AccruedCost:
    """Shaped like a FarmCost, so the margin report adds it as one more cost."""

    date: date
    category: str
    amount: Decimal
    lot_id: None = None
    deleted_at: None = None


def accrued_costs(
    contracts: Iterable[GrazingContract],
    stays: Iterable[GrazingStay],
    date_from: date,
    date_to: date,
) -> list[AccruedCost]:
    """One cost per contract and month, dated on the first counted day of that month."""
    stays = list(stays)
    out = []
    for contract in contracts:
        for key, amount in accrue_contract(contract, stays, date_from, date_to).items():
            year, month = (int(x) for x in key.split("-"))
            day = max(date(year, month, 1), date_from)
            out.append(AccruedCost(date=day, category=GRAZING_CATEGORY, amount=amount))
    return out


def open_heads(stays: Iterable[GrazingStay], contract_id, on_date: date) -> int:
    """Animals on the pasture on `on_date`."""
    return sum(
        1
        for s in stays
        if s.deleted_at is None
        and s.contract_id == contract_id
        and s.start_date <= on_date
        and (s.end_date is None or s.end_date >= on_date)
    )
