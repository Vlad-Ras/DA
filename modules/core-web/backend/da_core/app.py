"""Точка запуска модуля A. Бизнес-операции добавляются в следующих этапах."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException


def create_app(web_root: Path | None = None) -> FastAPI:
    root = web_root if web_root is not None else Path("/da/web")
    app = FastAPI(title="DA Core", docs_url=None, redoc_url=None, openapi_url=None)

    def error(request: Request, status: int, code: str, message: str) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            content={"code": code, "message": message, "requestId": request.state.request_id},
        )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.request_id = str(uuid4())
        response = await call_next(request)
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
        return {"status": "ok"}

    @app.get("/", include_in_schema=False, response_model=None)
    async def index(request: Request) -> Response:
        if not (root / "index.html").is_file():
            return error(request, 503, "WEB_UNAVAILABLE", "Веб-приложение недоступно")
        return FileResponse(root / "index.html", media_type="text/html")

    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="web-assets")
    return app


app = create_app()
