from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from src.domain.models.health_record import HealthRecord
from src.infrastructure.db.session import SQLAlchemyUnitOfWork
from src.infrastructure.reports.pdf_generator import PDFGenerator
from src.infrastructure.reports.report_service import ReportService
from src.interfaces.http.schemas.reports import ReportRequest
from tests.unit.db_helpers import make_animal, make_production, sqlite_session_factory

TENANT = uuid4()
D = date(2026, 10, 10)


async def test_without_deliveries_revenue_is_the_sellable_production_estimate(tmp_path):
    async with sqlite_session_factory(tmp_path / "fin.db") as factory:
        async with SQLAlchemyUnitOfWork(factory) as uow:
            ok, sick = make_animal(TENANT, "V-1"), make_animal(TENANT, "V-2")
            uow.session.add_all([ok, sick])
            await uow.session.flush()
            for animal, vol in ((ok, "10"), (sick, "6")):
                p = make_production(TENANT, animal.id, D, vol)
                p.amount = Decimal(vol) / 2
                uow.session.add(p)
            r = HealthRecord.create(
                tenant_id=TENANT,
                animal_id=sick.id,
                event_type="TREATMENT",
                occurred_at=datetime(2026, 10, 9, 15, tzinfo=UTC),
                withdrawal_days=3,
            )
            r.recompute_withdrawal()
            await uow.health_records.add(r)
            await uow.commit()
        async with SQLAlchemyUnitOfWork(factory) as uow:
            report = await ReportService(PDFGenerator()).generate_financial_report(
                TENANT, ReportRequest(date_from=D, date_to=D, format="json"), uow
            )
        summary = report.data["summary"]
        assert summary["revenue_source"] == "production_estimate"
        assert summary["total_revenue"] == 5.0  # the cow in withdrawal is left out
        assert summary["delivery_revenue"] == 0
        assert summary["avg_price_per_liter"] == 0.5
        assert report.data["period_revenue"] == {"10/10": 5.0}
