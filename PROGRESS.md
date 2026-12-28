# PROGRESS — модуль B (Files)

## План коммитов (MVP)

1. [x] chore(files): skeleton + /health + /da/health + /da/migrate
2. [x] feat(files): api stubs — 16 endpoints, 501 Not Implemented
3. [x] feat(files): db models + alembic + real /da/migrate + /health checks DB+storage
4. [x] feat(files): storage backend (local), upload sessions API (create / get / cancel)
5. [x] feat(files): appendUpload (PATCH с Upload-Offset) + completeUpload (SHA-256, File+FileVersion)
6. [ ] feat(files): files API (list / get / delete / restore)
7. [ ] feat(files): versions API (list / get / download / restore)
8. [ ] feat(files): intake API
9. [ ] feat(files): D mocks (auth/check + audit/events) + X-Service-Token
10. [ ] feat(files): idempotency-key middleware
11. [ ] feat(files): ETag / If-Match middleware
12. [ ] feat(files): quota + reservation (полноценно; сейчас простая проверка)
13. [ ] test(files): acceptance scenarios

## Статус API (модуль B)

Все эндпоинты зарегистрированы, возвращают 501 Not Implemented.
Контракт: `contracts/openapi.yaml` 0.5.0 — источник истины.

| operationId | Method | Path |
|---|---|---|
| createUpload | POST | /api/v1/uploads |
| getUpload | GET | /api/v1/uploads/{id} |
| appendUpload | PATCH | /api/v1/uploads/{id} |
| cancelUpload | DELETE | /api/v1/uploads/{id} |
| completeUpload | POST | /api/v1/uploads/{id}/complete |
| listFiles | GET | /api/v1/files |
| getFile | GET | /api/v1/files/{id} |
| deleteFile | DELETE | /api/v1/files/{id} |
| listVersions | GET | /api/v1/files/{id}/versions |
| getVersion | GET | /api/v1/files/{id}/versions/{versionId} |
| downloadVersion | GET | /api/v1/files/{id}/versions/{versionId}/download |
| restoreVersion | POST | /api/v1/files/{id}/versions/{versionId}/restore |
| restoreFile | POST | /api/v1/files/{id}/restore |
| listIntake | GET | /api/v1/intake |
| getIntake | GET | /api/v1/intake/{id} |
| assignIntake | PUT | /api/v1/intake/{id}/assignment |

## Принятые решения

- Стек: Python 3.12, FastAPI, PostgreSQL, SQLAlchemy 2.0, Alembic.
- Контракт: `contracts/openapi.yaml` 0.5.0.
- Код модуля B: `files/`.
- Сервис compose: `files`, порт 8080.
- Healthcheck: `/da/health` → `GET http://127.0.0.1:8080/health`.
- Migrate: `/da/migrate` (entrypoint сервиса `files-migrate`).
- DB: da_files / schema da_files (миграции под da_files_migrate).
- Storage: `DA_FILES_ROOT=/data/files` (bind с `/mnt/storage/da/files`).
- Квота: `DA_FILE_QUOTA_BYTES` (default 30 GiB).
- A и D — моки в dev/test.
- Ветка разработки: `develop` через PR из `feature/files`.
- Заглушки API возвращают 501 с телом `{code, message, correlationId}`.
- `Error.requestId` (uuid), не `correlationId`. Заголовки `X-Correlation-Id` / `X-Request-Id` тоже отдаём.
- `Upload.state`: pending | complete | cancelled | failed (по контракту).
- `Version.name`, `mediaType`, `source`, nullable `authorId` — по контракту.
- `File.revision` (ETag) в JSON не выводится; `File.deleted` = `state != 'active'`.
- `audit_outbox` заведён в схеме (задел под B-16).
- Storage: локальный бэкенд `modules/files/storage.py`.
  Ключи: `uploads/{session_id}`, `permanent/{version_id}` — генерирует сервер.
  Валидация ключа: без абсолютных путей, `..`, выхода из root через симлинки.
- Dev-auth: `X-User-Id` header или фиксированный UUID (`modules/files/auth.py`).
  TODO: D `/internal/v1/auth/check` с X-Service-Token + Bearer.
- `maxChunkSize = 8388608` (8 МиБ) — константа, по контракту.
- `Upload` TTL = 24 часа (константа `UPLOAD_TTL_HOURS`).
- Квота в `create_upload`: сумма `size` pending-сессий + size новой ≤ `DA_FILE_QUOTA_BYTES`.
- `POST /uploads` (201) возвращает `Location` и `Upload-Offset: 0`.
- `GET /uploads/{id}` (200) возвращает `Upload-Offset`.
- `DELETE /uploads/{id}` (204) идемпотентен: повторный вызов на cancelled → 204;
  на complete → 409.
- PATCH /uploads: optimistic locking через `UPDATE ... WHERE offset = expected`;
  неверный offset → 409 UploadOffsetConflict + заголовок `Upload-Offset`.
- PATCH /uploads: лимит `maxChunkSize` (8 МиБ) за запрос; `offset + total ≤ size`.
- completeUpload: `SELECT ... FOR UPDATE` на session; идемпотентен
  (повтор на complete → 200 с тем же результатом).
- completeUpload: копирует temp → permanent (`permanent/{version_id}`)
  с одновременным SHA-256; несоответствие → 422, объект удаляется.
- completeUpload: новый файл → File(state=active, revision=1) + FileVersion(number=1);
  для target_file_id → FileVersion(number=max+1), File.revision += 1.
- temp-файл удаляется после успешного complete; при ошибке — permanent удаляется.


## Открытые вопросы

- Какой путь gateway использует для B (проверено: `/health` работает на `da.roften.ru/health`).
- Схемы из `components.schemas`: Upload, UploadInput, UploadOffsetConflict,
  File, Version, Intake, Error, AccessCheck, DeferredUserAuditInput, AuditInput.