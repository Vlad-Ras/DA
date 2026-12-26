# PROGRESS — модуль B (Files)

## План коммитов (MVP)

1. [x] chore: skeleton + /health + /da/health + /da/migrate
2. [ ] feat: db models + alembic + /da/migrate = alembic upgrade head
3. [ ] feat: storage backend (local, под DA_FILES_ROOT)
4. [ ] feat: uploads API (create / get / patch / delete / complete)
5. [ ] feat: files API (list / get / delete / restore)
6. [ ] feat: versions API (list / get / download / restore)
7. [ ] feat: intake API
8. [ ] feat: D mocks (auth/check + audit/events) + X-Service-Token
9. [ ] feat: idempotency-key middleware
10. [ ] feat: ETag / If-Match middleware
11. [ ] feat: quota + reservation
12. [ ] test: acceptance scenarios

## Принятые решения

- Стек: Python 3.12, FastAPI, PostgreSQL, SQLAlchemy 2.0, Alembic.
- Контракт: contracts/openapi.yaml 0.5.0.
- Код модуля B: `files/`.
- Сервис compose: `files`, порт 8080.
- Healthcheck: `/da/health` → `GET http://127.0.0.1:8080/health`.
- Migrate: `/da/migrate` (entrypoint сервиса `files-migrate`).
- DB: da_files / schema da_files (миграции под da_files_migrate).
- Storage: DA_FILES_ROOT=/data/files (bind с /mnt/storage/da/files).
- Квота: DA_FILE_QUOTA_BYTES (default 30 GiB).
- A и D — моки в dev/test.
- Ветка разработки: develop.

## Открытые вопросы

- Точный путь, по которому release-driver находит Dockerfile модуля.
- components/schemas из openapi.yaml: Upload, UploadInput, UploadOffsetConflict,
  File, Version, Intake, Error, AccessCheck, DeferredUserAuditInput, AuditInput.
- Точный заголовок для serviceAuth (X-Service-Token?) и какой токен использует B→D.