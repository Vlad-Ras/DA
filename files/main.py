from uuid import uuid4

from fastapi import FastAPI, Request

from files.api_stubs import router as api_stubs_router
from files.config import settings

# Версия синхронизирована с contracts/openapi.yaml (info.version)
app = FastAPI(
    title="DA Files (module B)",
    version="0.5.0",
)


@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    cid = request.headers.get("X-Correlation-Id") or str(uuid4())
    request.state.correlation_id = cid
    response = await call_next(request)
    response.headers["X-Correlation-Id"] = cid
    return response


@app.get("/health", tags=["Service"])
def health() -> dict:
    """Контракт: 200 {"status":"ok"}; 503 при недоступности зависимостей.

    Реальная проверка БД и хранилища появится в коммите #2.
    """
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