from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    DECIMAL,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.infrastructure.db.base import Base


class LivestockTradeORM(Base):
    __tablename__ = "livestock_trades"
    __table_args__ = (Index("idx_livestock_trades_tenant_date", "tenant_id", "date"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    contact_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("buyers.id"), nullable=True
    )
    pricing: Mapped[str] = mapped_column(String(10), nullable=False)
    price_per_kg: Mapped[str | None] = mapped_column(DECIMAL(10, 4), nullable=True)
    price_per_head: Mapped[str | None] = mapped_column(DECIMAL(12, 2), nullable=True)
    total_amount: Mapped[str | None] = mapped_column(DECIMAL(14, 2), nullable=True)
    transport_cost: Mapped[str] = mapped_column(DECIMAL(12, 2), nullable=False, default=0)
    commission_cost: Mapped[str] = mapped_column(DECIMAL(12, 2), nullable=False, default=0)
    other_costs: Mapped[str] = mapped_column(DECIMAL(12, 2), nullable=False, default=0)
    channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    weight_method: Mapped[str] = mapped_column(String(10), nullable=False, default="BALANZA")
    guide_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    voided_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class LivestockTradeAnimalORM(Base):
    __tablename__ = "livestock_trade_animals"
    __table_args__ = (
        UniqueConstraint("trade_id", "animal_id", name="ux_trade_animals_trade_animal"),
        Index("idx_trade_animals_animal", "tenant_id", "animal_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    trade_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("livestock_trades.id"), nullable=False
    )
    animal_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("animals.id"), nullable=False
    )
    weight_kg: Mapped[str | None] = mapped_column(DECIMAL(8, 2), nullable=True)
    amount: Mapped[str | None] = mapped_column(DECIMAL(12, 2), nullable=True)
    event_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    weight_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
