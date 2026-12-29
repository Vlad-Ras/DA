import os
import asyncio

from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from files.intake_api import router as intake_router
from files.files_api import router as files_router
from files.uploads import router as uploads_router
from files.config import settings
from files.db import engine
from files.d_auth import d_auth_middleware
from files.audit_worker import audit_worker_loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(audit_worker_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

app = FastAPI(
    title="DA Files (module B)",
    version="0.5.0",
    lifespan=lifespan,
)

app.middleware("http")(d_auth_middleware)
@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    incoming = request.headers.get("X-Correlation-Id") or request.headers.get("X-Request-Id")
    if incoming:
        try:
            UUID(incoming)
            rid = incoming
        except ValueError:
            rid = str(uuid4())
    else:
        rid = str(uuid4())
    request.state.request_id = rid
    response = await call_next(request)
    response.headers["X-Correlation-Id"] = rid
    response.headers["X-Request-Id"] = rid
    return response


@app.get("/health", tags=["Service"])
def health(request: Request):
    """Контракт: 200 {"status":"ok"}; 503 при недоступности зависимостей."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        if not Path(settings.da_files_root).is_dir() or not os.access(settings.da_files_root, os.R_OK | os.W_OK | os.X_OK):
            raise RuntimeError("storage root is not mounted")
    except Exception:
        rid = request.state.request_id
        return JSONResponse(
            status_code=503,
            content={
                "code": "SERVICE_UNAVAILABLE",
                "message": "dependencies unavailable",
                "requestId": rid,
            },
        )
    return {"status": "ok"}


app.include_router(intake_router)
app.include_router(uploads_router)
app.include_router(files_router)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "files.main:app",
        host="0.0.0.0",
        port=8080,
        log_level=settings.da_log_level.lower(),
    )
