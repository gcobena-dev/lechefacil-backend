from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.application.interfaces.unit_of_work import UnitOfWork


def create_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(database_url, echo=False, future=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


class SQLAlchemyUnitOfWork(UnitOfWork):
    def __init__(self, session_factory: Callable[[], AsyncSession]) -> None:
        self._session_factory = session_factory
        self.session: AsyncSession | None = None
        self.events: list[object] = []
        self.animals = None
        self.animal_statuses = None
        self.lactations = None
        self.animal_events = None
        self.animal_parentage = None
        self.animal_certificates = None
        self.users = None
        self.memberships = None
        self.attachments = None
        self.buyers = None
        self.milk_prices = None
        self.tenant_config = None
        self.milk_productions = None
        self.milk_deliveries = None
        self.breeds = None
        self.lots = None
        self.one_time_tokens = None
        self.health_records = None
        self.sire_catalog = None
        self.semen_inventory = None
        self.inseminations = None
        self.scale_devices = None
        self.scale_device_records = None
        self.access_requests = None
        self.health_protocols = None
        self.udder_tests = None
        self.farm_costs = None
        self.animal_weights = None
        self.grazing = None
        self.livestock_trades = None
        self.livestock_prices = None

    async def __aenter__(self) -> UnitOfWork:
        self.session = self._session_factory()
        from src.infrastructure.repos.access_requests_sqlalchemy import (
            AccessRequestsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.animal_certificates_sqlalchemy import (
            AnimalCertificatesSQLAlchemyRepository,
        )
        from src.infrastructure.repos.animal_events_sqlalchemy import (
            AnimalEventsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.animal_parentage_sqlalchemy import (
            AnimalParentageSQLAlchemyRepository,
        )
        from src.infrastructure.repos.animal_statuses_sqlalchemy import AnimalStatusesSqlAlchemyRepo
        from src.infrastructure.repos.animals_sqlalchemy import AnimalsSQLAlchemyRepository
        from src.infrastructure.repos.attachments_sqlalchemy import AttachmentsSQLAlchemyRepository
        from src.infrastructure.repos.breeds_sqlalchemy import BreedsSQLAlchemyRepository
        from src.infrastructure.repos.buyers_sqlalchemy import BuyersSQLAlchemyRepository
        from src.infrastructure.repos.health_protocols_sqlalchemy import (
            HealthProtocolsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.health_records_sqlalchemy import (
            HealthRecordsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.inseminations_sqlalchemy import (
            InseminationsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.lactations_sqlalchemy import LactationsSQLAlchemyRepository
        from src.infrastructure.repos.lots_sqlalchemy import LotsSQLAlchemyRepository
        from src.infrastructure.repos.memberships_sqlalchemy import MembershipsSQLAlchemyRepository
        from src.infrastructure.repos.milk_deliveries_sqlalchemy import (
            MilkDeliveriesSQLAlchemyRepository,
        )
        from src.infrastructure.repos.milk_prices_sqlalchemy import MilkPricesSQLAlchemyRepository
        from src.infrastructure.repos.milk_productions_sqlalchemy import (
            MilkProductionsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.one_time_tokens_sqlalchemy import OneTimeTokenRepository
        from src.infrastructure.repos.scale_device_records_sqlalchemy import (
            ScaleDeviceRecordsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.scale_devices_sqlalchemy import (
            ScaleDevicesSQLAlchemyRepository,
        )
        from src.infrastructure.repos.semen_inventory_sqlalchemy import (
            SemenInventorySQLAlchemyRepository,
        )
        from src.infrastructure.repos.sire_catalog_sqlalchemy import (
            SireCatalogSQLAlchemyRepository,
        )
        from src.infrastructure.repos.tenant_config_sqlalchemy import (
            TenantConfigSQLAlchemyRepository,
        )
        from src.infrastructure.repos.udder_tests_sqlalchemy import (
            UdderTestsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.users_sqlalchemy import UsersSQLAlchemyRepository

        self.animals = AnimalsSQLAlchemyRepository(self.session)
        self.animal_statuses = AnimalStatusesSqlAlchemyRepo(self.session)
        self.lactations = LactationsSQLAlchemyRepository(self.session)
        self.animal_events = AnimalEventsSQLAlchemyRepository(self.session)
        self.animal_parentage = AnimalParentageSQLAlchemyRepository(self.session)
        self.animal_certificates = AnimalCertificatesSQLAlchemyRepository(self.session)
        self.users = UsersSQLAlchemyRepository(self.session)
        self.memberships = MembershipsSQLAlchemyRepository(self.session)
        self.attachments = AttachmentsSQLAlchemyRepository(self.session)
        self.buyers = BuyersSQLAlchemyRepository(self.session)
        self.milk_prices = MilkPricesSQLAlchemyRepository(self.session)
        self.tenant_config = TenantConfigSQLAlchemyRepository(self.session)
        self.milk_productions = MilkProductionsSQLAlchemyRepository(self.session)
        self.milk_deliveries = MilkDeliveriesSQLAlchemyRepository(self.session)
        self.breeds = BreedsSQLAlchemyRepository(self.session)
        self.lots = LotsSQLAlchemyRepository(self.session)
        self.one_time_tokens = OneTimeTokenRepository(self.session)
        self.health_records = HealthRecordsSQLAlchemyRepository(self.session)
        self.sire_catalog = SireCatalogSQLAlchemyRepository(self.session)
        self.semen_inventory = SemenInventorySQLAlchemyRepository(self.session)
        self.inseminations = InseminationsSQLAlchemyRepository(self.session)
        self.scale_devices = ScaleDevicesSQLAlchemyRepository(self.session)
        self.scale_device_records = ScaleDeviceRecordsSQLAlchemyRepository(self.session)
        self.access_requests = AccessRequestsSQLAlchemyRepository(self.session)
        self.health_protocols = HealthProtocolsSQLAlchemyRepository(self.session)
        self.udder_tests = UdderTestsSQLAlchemyRepository(self.session)
        from src.infrastructure.repos.animal_weights_sqlalchemy import (
            AnimalWeightsSQLAlchemyRepository,
        )
        from src.infrastructure.repos.farm_costs_sqlalchemy import FarmCostsSQLAlchemyRepository

        self.farm_costs = FarmCostsSQLAlchemyRepository(self.session)
        self.animal_weights = AnimalWeightsSQLAlchemyRepository(self.session)
        from src.infrastructure.repos.grazing_sqlalchemy import GrazingSQLAlchemyRepository

        self.grazing = GrazingSQLAlchemyRepository(self.session)
        from src.infrastructure.repos.livestock_trades_sqlalchemy import (
            LivestockTradesSQLAlchemyRepository,
        )

        self.livestock_trades = LivestockTradesSQLAlchemyRepository(self.session)
        from src.infrastructure.repos.livestock_prices_sqlalchemy import (
            LivestockPricesSQLAlchemyRepository,
        )

        self.livestock_prices = LivestockPricesSQLAlchemyRepository(self.session)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if not self.session:
            return
        try:
            if exc:
                await self.session.rollback()
        finally:
            await self.session.close()
            self.session = None
            self.events = []
            self.animals = None
            self.animal_statuses = None
            self.lactations = None
            self.animal_events = None
            self.animal_parentage = None
            self.animal_certificates = None
            self.users = None
            self.memberships = None
            self.attachments = None
            self.buyers = None
            self.milk_prices = None
            self.tenant_config = None
            self.milk_productions = None
            self.milk_deliveries = None
            self.breeds = None
            self.lots = None
            self.one_time_tokens = None
            self.health_records = None
            self.sire_catalog = None
            self.semen_inventory = None
            self.inseminations = None
            self.scale_devices = None
            self.scale_device_records = None
            self.access_requests = None

    async def commit(self) -> None:
        if not self.session:
            return
        await self.session.commit()

    async def rollback(self) -> None:
        if not self.session:
            return
        await self.session.rollback()

    def add_event(self, event: object) -> None:
        self.events.append(event)

    def drain_events(self) -> list[object]:
        events, self.events = self.events, []
        return events
