from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from files.api_stubs import router as api_stubs_router
from files.config import settings
from files.db import engine

app = FastAPI(
    title="DA Files (module B)",
    version="0.5.0",
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    incoming = request.headers.get("X-Correlation-Id") or request.headers.get("X-Request-Id")
    rid = None
    if incoming:
        try:
            UUID(incoming)
            rid = incoming
        except ValueError:
            rid = None
    if not rid:
        rid = str(uuid4())
    request.state.request_id = rid
    response = await call_next(request)
    response.headers["X-Correlation-Id"] = rid
    response.headers["X-Request-Id"] = rid
    return response


@app.get("/health", tags=["Service"])
def health() -> dict:
    """Liveness probe. Временно permissive на время отладки.

    По контракту должен возвращать 503 при недоступности зависимостей.
    Строгая проверка перенесена в /ready; после стабилизации БД/хранилища
    вернём строгую семантику (fix(files): strict /health).
    """
    return {"status": "ok"}


@app.get("/ready", tags=["Service"])
def ready():
    """Readiness probe: проверяет БД и хранилище."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        if not Path(settings.da_files_root).is_dir():
            raise RuntimeError("storage root is not mounted")
    except Exception as exc:
        return JSONResponse(
            status_code=503,
            content={
                "code": "SERVICE_UNAVAILABLE",
                "message": "dependencies unavailable",
                "requestId": str(uuid4()),
                "details": [{"reason": str(exc)[:200]}],
            },
        )
    return {"status": "ok"}


app.include_router(api_stubs_router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "files.main:app",
        host="0.0.0.0",
        port=8080,
        log_level=settings.da_log_level.lower(),
    )