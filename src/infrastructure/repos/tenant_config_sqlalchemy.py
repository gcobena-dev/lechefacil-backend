from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.interfaces.repositories.tenant_config import TenantConfigRepository
from src.domain.models.tenant_config import TenantConfig
from src.infrastructure.db.orm.tenant_config import TenantConfigORM


class TenantConfigSQLAlchemyRepository(TenantConfigRepository):
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _to_domain(self, orm: TenantConfigORM) -> TenantConfig:
        return TenantConfig(
            tenant_id=orm.tenant_id,
            name=orm.name,
            location=orm.location,
            default_buyer_id=orm.default_buyer_id,
            default_density=orm.default_density,
            default_delivery_input_unit=orm.default_delivery_input_unit,
            default_production_input_unit=orm.default_production_input_unit,
            default_currency=orm.default_currency,
            default_price_per_l=orm.default_price_per_l,
            min_breeding_age_months=orm.min_breeding_age_months,
            min_breeding_weight_kg=orm.min_breeding_weight_kg,
            milk_enabled=orm.milk_enabled,
            beef_enabled=orm.beef_enabled,
            target_sale_weight_kg=orm.target_sale_weight_kg,
            min_adg_kg_day=orm.min_adg_kg_day,
            updated_at=orm.updated_at,
        )

    async def get(self, tenant_id: UUID) -> TenantConfig | None:
        result = await self.session.execute(
            select(TenantConfigORM).where(TenantConfigORM.tenant_id == tenant_id)
        )
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None

    async def upsert(self, config: TenantConfig) -> TenantConfig:
        orm = await self.session.get(TenantConfigORM, config.tenant_id)
        if orm is None:
            orm = TenantConfigORM(
                tenant_id=config.tenant_id,
                name=config.name,
                location=config.location,
                default_buyer_id=config.default_buyer_id,
                default_density=config.default_density,
                default_delivery_input_unit=config.default_delivery_input_unit,
                default_production_input_unit=config.default_production_input_unit,
                default_currency=config.default_currency,
                default_price_per_l=config.default_price_per_l,
                min_breeding_age_months=config.min_breeding_age_months,
                min_breeding_weight_kg=config.min_breeding_weight_kg,
                milk_enabled=config.milk_enabled,
                beef_enabled=config.beef_enabled,
                target_sale_weight_kg=config.target_sale_weight_kg,
                min_adg_kg_day=config.min_adg_kg_day,
            )
            self.session.add(orm)
            await self.session.flush()
            return self._to_domain(orm)
        # Update existing fields from domain in case of explicit upsert usage
        orm.name = config.name
        orm.location = config.location
        orm.default_buyer_id = config.default_buyer_id
        orm.default_density = config.default_density
        orm.default_delivery_input_unit = config.default_delivery_input_unit
        orm.default_production_input_unit = config.default_production_input_unit
        orm.default_currency = config.default_currency
        orm.default_price_per_l = config.default_price_per_l
        orm.min_breeding_age_months = config.min_breeding_age_months
        orm.min_breeding_weight_kg = config.min_breeding_weight_kg
        orm.milk_enabled = config.milk_enabled
        orm.beef_enabled = config.beef_enabled
        orm.target_sale_weight_kg = config.target_sale_weight_kg
        orm.min_adg_kg_day = config.min_adg_kg_day
        await self.session.flush()
        return self._to_domain(orm)

    async def update(self, tenant_id: UUID, data: dict) -> TenantConfig | None:
        stmt = (
            update(TenantConfigORM)
            .where(TenantConfigORM.tenant_id == tenant_id)
            .values(**data)
            .returning(TenantConfigORM)
        )
        result = await self.session.execute(stmt)
        orm = result.scalar_one_or_none()
        return self._to_domain(orm) if orm else None
