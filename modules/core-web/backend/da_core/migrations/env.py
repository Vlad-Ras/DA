import asyncio

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from da_core.db import SCHEMA, database_url


def migrate(conn: Connection) -> None:
    context.configure(connection=conn, version_table_schema=SCHEMA, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()


async def run() -> None:
    url = database_url(migration=True)
    if url is None:
        raise RuntimeError("Missing or invalid DA migration database configuration")
    engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.connect() as conn:
            await conn.run_sync(migrate)
    finally:
        await engine.dispose()


asyncio.run(run())
