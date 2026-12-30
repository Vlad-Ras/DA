import os

from sqlalchemy import URL, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

SCHEMA = "da_core"


def database_url(*, migration: bool = False) -> URL | None:
    expected_user = "da_core_migrate" if migration else "da_core"
    host = os.getenv("DA_DB_HOST")
    user = os.getenv("DA_DB_USER")
    password = os.getenv("DA_DB_PASSWORD")
    name = os.getenv("DA_DB_NAME")
    if (
        not host
        or not password
        or not name
        or user != expected_user
        or os.getenv("DA_DB_SCHEMA") != SCHEMA
    ):
        return None
    try:
        port = int(os.getenv("DA_DB_PORT", "5432"))
    except ValueError:
        return None
    if not 1 <= port <= 65535:
        return None
    # Unix socket lookup is also supported for offline PostgreSQL CI.
    return URL.create(
        "postgresql+asyncpg",
        username=user,
        password=password,
        host=host,
        port=port,
        database=name,
    )


def runtime_engine() -> AsyncEngine | None:
    url = database_url()
    if url is None:
        return None
    return create_async_engine(
        url,
        pool_size=3,
        max_overflow=2,
        pool_timeout=3,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "timeout": 3,
            "command_timeout": 8,
        },
    )


async def database_ready(engine: AsyncEngine | None) -> bool:
    if engine is None:
        return False
    try:
        async with engine.connect() as conn:
            version = await conn.scalar(text("SELECT version_num FROM da_core.alembic_version"))
            if not isinstance(version, str) or not version:
                return False
            # Verify runtime can read required tables, not only that server is reachable.
            await conn.execute(
                text("SELECT id, name, revision, archived FROM da_core.workflow_templates LIMIT 1")
            )
            await conn.execute(
                text(
                    "SELECT workflow_id, external_status, position "
                    "FROM da_core.workflow_draft_stages LIMIT 1"
                )
            )
            await conn.execute(
                text(
                    "SELECT event_id, actor_id, occurred_at, correlation_id "
                    "FROM da_core.outbox_events LIMIT 1"
                )
            )
            await conn.execute(text("SELECT id, snapshot FROM da_core.workflow_history LIMIT 1"))
            await conn.execute(
                text("SELECT id, definition FROM da_core.workflow_field_definitions LIMIT 1")
            )
            await conn.execute(
                text(
                    "SELECT actor_id, key_hash, response, etag "
                    "FROM da_core.idempotency_keys LIMIT 1"
                )
            )
            await conn.execute(text("SELECT id, number, revision FROM da_core.orders LIMIT 1"))
            await conn.execute(text("SELECT policy FROM da_core.order_number_policy LIMIT 1"))
            await conn.execute(text("SELECT id, definition FROM da_core.order_fields LIMIT 1"))
            await conn.execute(text("SELECT user_id, kind FROM da_core.order_participants LIMIT 1"))
            await conn.execute(text("SELECT id, occurred_at FROM da_core.order_history LIMIT 1"))
            await conn.execute(text("SELECT id, snapshot FROM da_core.workflow_versions LIMIT 1"))
            await conn.execute(text("SELECT id, state, accepted FROM da_core.order_stages LIMIT 1"))
            await conn.execute(
                text("SELECT stage_id, dependency_id FROM da_core.stage_dependencies LIMIT 1")
            )
            await conn.execute(
                text("SELECT source_id, target_id FROM da_core.order_relations LIMIT 1")
            )
            await conn.execute(
                text("SELECT id, state, file_id, version_id FROM da_core.document_links LIMIT 1")
            )
            await conn.execute(
                text("SELECT id, audience, revision FROM da_core.order_comments LIMIT 1")
            )
            await conn.execute(
                text("SELECT id,state,partner_id FROM da_core.partner_tasks LIMIT 1")
            )
            await conn.execute(text("SELECT id,state,customer_id FROM da_core.inquiries LIMIT 1"))
            await conn.execute(
                text("SELECT user_id,revision FROM da_core.user_preferences LIMIT 1")
            )
            await conn.execute(
                text("SELECT event_id,user_id FROM da_core.notification_inbox LIMIT 1")
            )
        return True
    except (SQLAlchemyError, OSError, TimeoutError):
        return False
