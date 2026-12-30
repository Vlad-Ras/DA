"""Module A HTTP entry point."""

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from starlette.exceptions import HTTPException

from da_core.audit_delivery import deliver_loop
from da_core.auth import AuthClient
from da_core.db import database_ready, runtime_engine
from da_core.errors import ApiFailure, error, unavailable
from da_core.file_storage import FileStorageClient
from da_core.material_api import build_material_router
from da_core.notification_worker import run_notifications
from da_core.order_api import build_router
from da_core.order_service import OrderService
from da_core.production_api import build_production_router
from da_core.rate_limit import RateLimitExceeded, RequestLimiter, is_public_a_path
from da_core.workflows import WorkflowInput, create_workflow, get_workflow
from da_core.workspace_api import build_workspace_router

log = logging.getLogger(__name__)


def create_app(
    web_root: Path | None = None,
    *,
    auth_transport: httpx.AsyncBaseTransport | None = None,
    storage_transport: httpx.AsyncBaseTransport | None = None,
    run_outbox_worker: bool = True,
    rate_limiter: RequestLimiter | None = None,
) -> FastAPI:
    root = web_root if web_root is not None else Path("/da/web")
    engine = runtime_engine()
    limiter = rate_limiter if rate_limiter is not None else RequestLimiter()
    auth = AuthClient(auth_transport, limiter=limiter)
    storage = FileStorageClient(storage_transport)
    order_service = None
    if engine is not None:
        try:
            order_service = OrderService(
                engine,
                ZoneInfo(os.getenv("DA_ORGANIZATION_TIMEZONE", "Europe/Moscow")),
            )
        except ZoneInfoNotFoundError:
            log.error("Organization timezone configuration is invalid")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        tasks = []
        if engine is not None and run_outbox_worker:
            if auth.service_token and auth.url:
                tasks.append(asyncio.create_task(deliver_loop(engine, auth)))
            if order_service is not None:
                tasks.append(asyncio.create_task(run_notifications(engine, order_service.timezone)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task
            if engine is not None:
                await engine.dispose()

    app = FastAPI(
        title="DA Core",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.request_id = str(uuid4())
        try:
            retry_after = limiter.global_request() if is_public_a_path(request.url.path) else None
            if retry_after is None:
                response = await call_next(request)
            else:
                failure = RateLimitExceeded(retry_after)
                response = error(request, failure.status, failure.code, failure.message)
                response.headers["Retry-After"] = str(retry_after)
        except Exception:
            # Never include exception text (SQL parameters, tokens or user payload).
            log.error("Unhandled request error; requestId=%s", request.state.request_id)
            response = error(request, 500, "INTERNAL_ERROR", "Внутренняя ошибка")
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; object-src 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.exception_handler(ApiFailure)
    async def api_error(request: Request, exc: ApiFailure) -> JSONResponse:
        response = error(request, exc.status, exc.code, exc.message)
        if isinstance(exc, RateLimitExceeded):
            response.headers["Retry-After"] = str(exc.retry_after)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, _: RequestValidationError) -> JSONResponse:
        return error(request, 422, "VALIDATION_ERROR", "Некорректные данные запроса")

    @app.exception_handler(SQLAlchemyError)
    async def db_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        log.error("Database operation failed; requestId=%s", request.state.request_id)
        if isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", "") in ("23503", "23505"):
            return error(request, 409, "CONFLICT", "Конфликт данных")
        return error(request, 503, "DB_UNAVAILABLE", "База данных недоступна")

    @app.exception_handler(OSError)
    async def connection_error(request: Request, _: OSError) -> JSONResponse:
        return error(request, 503, "DB_UNAVAILABLE", "База данных недоступна")

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        message = {404: "Ресурс не найден", 405: "Метод не поддерживается"}.get(
            exc.status_code, "Запрос не выполнен"
        )
        return error(request, exc.status_code, code, message)

    @app.get("/live", include_in_schema=False)
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health", include_in_schema=False, response_model=None)
    async def health(request: Request) -> Response | dict[str, str]:
        if not (root / "index.html").is_file() or not (root / "assets").is_dir():
            return error(request, 503, "WEB_UNAVAILABLE", "Веб-приложение недоступно")
        if not await database_ready(engine):
            return error(request, 503, "DB_UNAVAILABLE", "База данных недоступна")
        if order_service is None:
            return error(request, 503, "CONFIG_UNAVAILABLE", "Настройки ядра недоступны")
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    async def index(request: Request) -> Response:
        if not (root / "index.html").is_file():
            return error(request, 503, "WEB_UNAVAILABLE", "Веб-приложение недоступно")
        return FileResponse(root / "index.html", media_type="text/html")

    @app.post("/api/v1/workflows", status_code=201)
    async def create(
        request: Request,
        payload: WorkflowInput,
        key: Annotated[str, Header(alias="Idempotency-Key", min_length=16, max_length=128)],
    ) -> JSONResponse:
        if len(request.headers.getlist("idempotency-key")) != 1 or not key.strip():
            raise ApiFailure(422, "VALIDATION_ERROR", "Некорректный ключ операции")
        actor = await auth.workflow_access(request, "workflows.write")
        if engine is None:
            raise unavailable()
        result, tag = await create_workflow(
            engine,
            actor,
            key,
            payload,
            UUID(request.state.request_id),
        )
        return JSONResponse(
            status_code=201,
            content=result.model_dump(mode="json"),
            headers={"Location": f"/api/v1/workflows/{result.id}", "ETag": tag},
        )

    @app.get("/api/v1/workflows/{id}")
    async def read(request: Request, id: UUID) -> JSONResponse:
        await auth.workflow_access(request, "workflows.read")
        if engine is None:
            raise unavailable()
        result, tag = await get_workflow(engine, id)
        return JSONResponse(content=result.model_dump(mode="json"), headers={"ETag": tag})

    app.include_router(build_router(auth, engine, order_service))
    app.include_router(build_production_router(auth, engine, order_service, storage))
    app.include_router(build_material_router(auth, engine, storage))
    app.include_router(build_workspace_router(auth, engine, storage))
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="web-assets")
    return app


app = create_app()
