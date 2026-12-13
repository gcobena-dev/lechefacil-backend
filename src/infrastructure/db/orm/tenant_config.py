from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DECIMAL, Boolean, DateTime, Integer, String, Uuid, false, func, true
from sqlalchemy.orm import Mapped, mapped_column

from src.infrastructure.db.base import Base


class TenantConfigORM(Base):
    __tablename__ = "tenant_configs"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, default="Mi Finca")
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    default_buyer_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    default_density: Mapped[str] = mapped_column(DECIMAL(4, 2), nullable=False, default="1.03")
    default_delivery_input_unit: Mapped[str] = mapped_column(String(8), nullable=False, default="l")
    default_production_input_unit: Mapped[str] = mapped_column(
        String(8), nullable=False, default="lb"
    )
    default_currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    default_price_per_l: Mapped[str | None] = mapped_column(DECIMAL(10, 4), nullable=True)
    min_breeding_age_months: Mapped[int] = mapped_column(
        Integer, nullable=False, default=15, server_default="15"
    )
    min_breeding_weight_kg: Mapped[str] = mapped_column(
        DECIMAL(6, 1), nullable=False, default=350, server_default="350"
    )
    milk_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    beef_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    target_sale_weight_kg: Mapped[str | None] = mapped_column(DECIMAL(6, 1), nullable=True)
    min_adg_kg_day: Mapped[str] = mapped_column(
        DECIMAL(4, 2), nullable=False, default="0.30", server_default="0.30"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
