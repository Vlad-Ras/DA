# DA — модуль A (Core/Web)

Этап M0: воспроизводимая основа FastAPI + React/TypeScript. Бизнес-операции
не реализованы, вход и данные не имитируются. Контракт — общий OpenAPI в
`contracts/openapi.yaml` (временно в PR №1). Структура и API B/C/D не изменены.

## Локальная проверка

Требуются Python 3.12, uv, Node.js 24 и npm. Lock-файлы обязательны.

```sh
cd modules/core-web/backend && uv sync --frozen --group dev
uv run ruff check . && uv run mypy da_core && uv run python -m pytest -q
cd ../frontend && npm ci && npm run lint && npm test && npm run build
```

Контейнер собирается из **корня репозитория**, как предусмотрено общим
release-driver:

```sh
docker build --target test -f modules/core-web/Dockerfile -t da/core-web-test:m0 .
docker run --rm --network none da/core-web-test:m0
docker build --target runtime -f modules/core-web/Dockerfile -t da/core-web:m0 .
docker run --rm --read-only --tmpfs /tmp -p 127.0.0.1:8080:8080 da/core-web:m0
```

`GET /live` — жив ли процесс; `GET /health` — доступна собранная веб-оболочка.
`/da/health` — проверка готовности для общего CI/CD.
`/da/migrate apply` на M0 не изменяет БД. На M1 будут отдельная схема A,
роль A и версионные миграции Alembic. До подключения БД необходимо
согласовать изоляцию ролей в общем deploy: текущий черновик использует
одного пользователя da. Не выдавать модулям общие привилегии.

Общий UI-kit и токены брендбука подключаются при создании рабочих экранов;
M0 содержит только честный технический экран, не демонстрацию функций.
