from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from src.config.settings import get_settings
from src.infrastructure.db.base import Base
from src.infrastructure.db.orm import (
    access_request,  # noqa: F401
    animal,  # noqa: F401
    animal_status,  # noqa: F401
    attachment,  # noqa: F401
    breed,  # noqa: F401
    buyer,  # noqa: F401
    lot,  # noqa: F401
    membership,  # noqa: F401
    milk_delivery,  # noqa: F401
    milk_price,  # noqa: F401
    milk_production,  # noqa: F401
    tenant_config,  # noqa: F401
    user,  # noqa: F401
    animal_event,  # noqa: F401
    animal_parentage,  # noqa: F401
    animal_certificate,  # noqa: F401
    lactation,  # noqa: F401
    notification,  # noqa: F401
    one_time_token,  # noqa: F401
    health_record,  # noqa: F401
    sire_catalog,  # noqa: F401
    semen_inventory,  # noqa: F401
    insemination,  # noqa: F401
    scale_device,  # noqa: F401
    scale_device_record,  # noqa: F401
    scheduled_alert_log,  # noqa: F401
    health_protocol,  # noqa: F401
    udder_test,  # noqa: F401
    farm_cost,  # noqa: F401
    animal_weight,  # noqa: F401
)

config = context.config

if config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

#: Every table lives in this schema. The first migrations create their tables
#: without naming it and rely on the search_path, the later ones name it.
SCHEMA = "lechefacil"


def get_url() -> str:
    return get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        version_table_schema=SCHEMA,
    )

    with context.begin_transaction():
        context.run_migrations()


def _prepare_schema(connection) -> None:
    """Make the migrations runnable on an empty database.

    Creates the schema when it is missing and puts it first in the search_path
    of this connection, so the early migrations that create tables without a
    schema land in it too. On a database that already has the schema (prod) it
    changes nothing: prod sets the same search_path at the database level.
    """
    if connection.dialect.name != "postgresql":
        return
    connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
    connection.execute(text(f"SET search_path TO {SCHEMA}, public"))


def do_run_migrations(connection) -> None:
    _prepare_schema(connection)
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        version_table_schema=SCHEMA,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable: AsyncEngine = create_async_engine(get_url(), poolclass=pool.NullPool)

    async def run_async_migrations() -> None:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
            await connection.commit()
        await connectable.dispose()

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
