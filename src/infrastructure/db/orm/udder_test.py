from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.infrastructure.db.base import Base


class UdderTestORM(Base):
    __tablename__ = "udder_tests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "animal_id"],
            ["animals.tenant_id", "animals.id"],
            name="fk_udder_tests_animal",
        ),
        Index(
            "idx_udder_tests_tenant_animal",
            "tenant_id",
            "animal_id",
            "tested_on",
            postgresql_where="deleted_at IS NULL",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    animal_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    tested_on: Mapped[date] = mapped_column(Date, nullable=False)
    method: Mapped[str] = mapped_column(String(10), nullable=False, default="CMT")
    q_ai: Mapped[str | None] = mapped_column(String(1), nullable=True)
    q_ad: Mapped[str | None] = mapped_column(String(1), nullable=True)
    q_pi: Mapped[str | None] = mapped_column(String(1), nullable=True)
    q_pd: Mapped[str | None] = mapped_column(String(1), nullable=True)
    scc: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
