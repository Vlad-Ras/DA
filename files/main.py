from fastapi import FastAPI

from files.config import settings

# Версия синхронизирована с contracts/openapi.yaml (info.version)
app = FastAPI(
    title="DA Files (module B)",
    version="0.5.0",
)


@app.get("/health", tags=["Service"])
def health() -> dict:
    """Контракт: 200 {"status":"ok"}; 503 при недоступности зависимостей.

    В коммите #2 добавим реальную проверку БД и хранилища.
    """
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "files.main:app",
        host="0.0.0.0",
        port=8080,
        log_level=settings.da_log_level.lower(),
    )