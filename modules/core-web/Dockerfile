# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS web-build
WORKDIR /build/modules/core-web/frontend
COPY packages/ui/package.json /build/packages/ui/package.json
COPY modules/core-web/frontend/package.json modules/core-web/frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY design/ /build/design/
COPY packages/ui/ /build/packages/ui/
COPY modules/core-web/frontend/ ./
RUN npm run format:check && npm run lint && npm test && npm run build

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS dependencies
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/da/.venv UV_LINK_MODE=copy UV_HTTP_TIMEOUT=120 UV_HTTP_RETRIES=3 UV_PYTHON_DOWNLOADS=never
WORKDIR /da/backend
COPY --from=ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 /uv /usr/local/bin/uv
COPY modules/core-web/backend/pyproject.toml modules/core-web/backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

FROM dependencies AS test-dependencies
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --group dev --no-install-project
# The test target runs a real PostgreSQL 17 cluster on a private Unix socket.
FROM postgres:17-bookworm@sha256:b05ed042e6779f57c6a9b67eb475035c254a7ac8b6dfb1280491aa5bd83da3b8 AS test
COPY --from=test-dependencies /usr/local /usr/local
COPY --from=test-dependencies /da/.venv /da/.venv
WORKDIR /da/backend
COPY modules/core-web/backend/ ./
COPY --from=web-build /build/modules/core-web/frontend/dist /da/web
COPY contracts/openapi.yaml /da/contracts/openapi.yaml
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/da/.venv/bin:$PATH" DA_TEST_PG_BIN="/usr/lib/postgresql/17/bin" DA_CONTRACT_PATH="/da/contracts/openapi.yaml"
USER postgres
ENTRYPOINT []
CMD ["sh", "-ec", "ruff check --no-cache . && mypy --cache-dir /tmp/da-mypy da_core && python -m pytest -q -p no:cacheprovider"]

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/da/.venv/bin:$PATH" PYTHONPATH="/da/backend"
WORKDIR /da/backend
COPY --from=dependencies /da/.venv /da/.venv
COPY modules/core-web/backend/da_core/ /da/backend/da_core/
COPY --from=web-build /build/modules/core-web/frontend/dist /da/web
COPY --chmod=755 modules/core-web/scripts/health /da/health
COPY --chmod=755 modules/core-web/scripts/migrate /da/migrate
USER 65532:65532
# Verify actual copied files as the runtime UID, not as the builder's root.
RUN test -r /da/web/index.html && test -x /da/web/assets \
    && test -x /da/health && test -x /da/migrate \
    && test -r /da/backend/da_core/migrations/env.py \
    && python -c "from zoneinfo import ZoneInfo; ZoneInfo('Europe/Moscow'); import da_core.app, da_core.migrate"
EXPOSE 8080
CMD ["uvicorn", "da_core.app:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
