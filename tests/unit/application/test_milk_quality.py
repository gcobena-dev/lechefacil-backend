from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from src.application.services.milk_quality import (
    QualityRules,
    delivery_quality,
    quality_adjustment,
    rules_by_buyer,
)
from src.domain.models.buyer import Buyer
from src.domain.models.milk_delivery import MilkDelivery
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.infrastructure.reports.pdf_generator import PDFGenerator
from src.infrastructure.reports.report_service import ReportService
from src.interfaces.http.schemas.reports import ReportRequest
from tests.unit.db_helpers import sqlite_session_factory

RULES = QualityRules(
    fat_base_pct=3.5,
    fat_bonus_per_tenth=0.002,
    protein_base_pct=3.0,
    protein_bonus_per_tenth=0.003,
    scc_tiers=[
        {"max": None, "adjustment_per_liter": -0.03},
        {"max": 200, "adjustment_per_liter": 0.01},
        {"max": 400, "adjustment_per_liter": 0},
    ],
    ufc_tiers=[{"max": 100, "adjustment_per_liter": 0.005}],
)


def test_fat_and_protein_by_whole_tenths_above_and_below_base():
    adj = quality_adjustment(RULES, fat_pct=Decimal("3.78"), protein_pct=Decimal("2.81"))
    assert adj.fat == Decimal("0.004")  # +2 tenths (0.08 dropped)
    assert adj.protein == Decimal("-0.003")  # -1 tenth (truncated toward zero)


def test_tiers_are_sorted_and_the_first_matching_applies():
    assert [t.max for t in RULES.scc_tiers] == [200, 400, None]
    assert quality_adjustment(RULES, scc=150).scc == Decimal("0.01")
    assert quality_adjustment(RULES, scc=200).scc == Decimal("0.01")  # max is inclusive
    assert quality_adjustment(RULES, scc=350).scc == Decimal("0")
    assert quality_adjustment(RULES, scc=900).scc == Decimal("-0.03")
    # above every bounded tier, no open tier: no adjustment
    assert quality_adjustment(RULES, bacteria_ufc=500).ufc == Decimal("0")
    assert quality_adjustment(RULES, bacteria_ufc=80).ufc == Decimal("0.005")


def test_missing_results_or_rules_add_nothing():
    assert quality_adjustment(None, fat_pct=Decimal("5")).per_liter == 0
    assert quality_adjustment(RULES).per_liter == 0


def test_delivery_totals():
    d = SimpleNamespace(
        volume_l=Decimal("500"),
        amount=Decimal("250.00"),
        fat_pct=Decimal("3.9"),
        protein_pct=None,
        scc=180,
        bacteria_ufc=None,
    )
    q = delivery_quality(d, RULES)
    assert q.per_liter == Decimal("0.0180")  # 4 tenths * 0.002 + 0.01
    assert q.total == Decimal("9.00")
    assert q.amount_with_quality == Decimal("259.00")


def test_rules_validation():
    with pytest.raises(ValidationError):
        QualityRules(scc_tiers=[{"max": 200, "adjustment_per_liter": 0}] * 2)
    with pytest.raises(ValidationError):
        QualityRules(unknown=1)
    stored = [SimpleNamespace(id=1, quality_rules={"bad": 1}), SimpleNamespace(id=2)]
    assert rules_by_buyer(stored) == {1: None, 2: None}


async def test_financial_report_adds_the_quality_adjustment(tmp_path):
    tenant = uuid4()
    day = date(2026, 10, 10)
    async with sqlite_session_factory(tmp_path / "q.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            buyer = Buyer.create(
                tenant_id=tenant, name="Planta", quality_rules=RULES.model_dump(mode="json")
            )
            await uow.buyers.add(buyer)
            await uow.milk_deliveries.add(
                MilkDelivery.create(
                    tenant_id=tenant,
                    buyer_id=buyer.id,
                    date_time=datetime(2026, 10, 10, 15, tzinfo=UTC),
                    volume_l=Decimal("100"),
                    price_snapshot=Decimal("0.5"),
                    currency="USD",
                    amount=Decimal("50"),
                    scc=150,
                )
            )
            await uow.commit()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            report = await ReportService(PDFGenerator()).generate_financial_report(
                tenant, ReportRequest(date_from=day, date_to=day, format="json"), uow
            )
    s = report.data["summary"]
    assert s["delivery_revenue"] == 50.0
    assert s["quality_adjustment"] == 1.0
    assert s["total_revenue"] == 51.0
    assert report.data["buyer_breakdown"][0]["total_revenue"] == 51.0
