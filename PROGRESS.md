# PROGRESS — модуль B (Files)

## План коммитов (MVP) — ЗАВЕРШЕНО

1. [x] chore(files): skeleton + /health + /da/health + /da/migrate
2. [x] feat(files): stub all 16 module B endpoints with 501
3. [x] feat(files): db models + alembic + real /da/migrate + /health checks DB+storage
4. [x] feat(files): storage backend (local) + upload sessions API (create / get / cancel)
5. [x] feat(files): appendUpload (PATCH с Upload-Offset) + completeUpload (SHA-256, File+FileVersion)
6. [x] feat(files): files API + versions + download (Range) + restore version
7. [x] feat(files): intake API + audit outbox
8. [x] docs(files): README + smoke-tests + PROGRESS finalization
9. [x] feat(files): D authorization middleware (/internal/v1/auth/check) + membership checks

## Что реализовано (MVP)

- 16 эндпоинтов по контракту OpenAPI 0.5.0 (uploads, files, versions, intake)
- Возобновляемая загрузка: сессии, `Upload-Offset`, `409` при конфликте, 8 МиБ chunk
- SHA-256 проверка на complete; идемпотентная финализация
- Версионирование: неизменяемые версии, restore создаёт новую запись
- HTTP Range (206/416), `ETag` = sha256 версии, `If-Range`
- ETag файла = `"<revision>"`, `If-Match` (428/412) на DELETE и restore
- Логическое удаление + restore, `deleted=true` фильтр в listFiles
- Квоты при `POST /uploads` (507 при превышении)
- audit_outbox: `record_audit` в upload.create и file.delete
- Health-check: `/health` проверяет БД и `DA_FILES_ROOT` (503 при недоступности)
- **B-10 (авторизация через D)**: middleware `d_auth_middleware` вызывает
  D `/internal/v1/auth/check` с `X-Service-Token` + `Bearer`. Permission —
  из маппинга (method, path) → `x-required-permission`. 401 без Bearer,
  403 при `allowed=false`, 503 при недоступности D (fail closed).
- **B-10 (membership)**: `ensure_order_access(request, order_id)` — второй
  вызов D для конкретного файла (orderId из БД). Кэшируется в `request.state`.
  Вызывается в getFile, deleteFile, restoreFile, listVersions, getVersion,
  downloadVersion, restoreVersion, createUpload, appendUpload, completeUpload,
  assignIntake.
- **B-14 (защита связанных файлов)**: при `DELETE /files/{id}` для файла с
  `order_id != null` проверяется доступность A (`DA_CORE_URL/health`);
  при недоступности A — 503, удаление отложено (fail closed).
- **B-09**: связи с этапами — зона A (`DocumentLink`); B предоставляет
  стабильные UUID файлов/версий и `order_id`, не дублирует `stage_id`.
- **B-16 (audit)**: события пишутся в `audit_outbox` в той же транзакции, что и
  действие; фоновый воркер `audit_worker_loop` (in-process, lifespan FastAPI)
  доставляет в D `/internal/v1/audit` каждые 30 сек, дедупликация по eventId,
  повтор при ошибке (attempts, last_error). Точки записи: upload.create,
  file.delete, file.version.create, file.restore, intake.assign.

## Что НЕ реализовано (TODO, вне MVP)

- **B-13**: импорт вложений из почты — доп. функция.
- **B-04, B-05, B-11**: папки, массовые операции, предпросмотр — доп. функции.
- **B-16 (actorId)**: события B доставляются в D без actorId (service-only,
  actorId=null) — воркер не имеет пользовательского Bearer. D `/internal/v1/audit`
  требует Bearer для user-атрибуции. Полная передача actorId — отдельная
  договорённость с D.
- **B-17**: веб-компоненты (фронт делает A/C).
- **B-19/B-20**: резервное копирование — инфраструктура (deploy/).
- **B-12 (расширенный)**: поиск по name/type/date/author — только listFiles
  с `orderId`, `deleted`, пагинацией.
- **Idempotency-Key**: проверяется наличие (400), но полный dedup по ключу
  не реализован. Повтор по state — идемпотентен.
- **B-14 (полная)**: проверка, что файл не используется в активных этапах
  (DocumentLink в A), не реализована — требует API от A «список документов
  по файлу/версии». Сейчас защита — только fail-closed при недоступности A.
- **B-10 (kind)**: `current_user_kind` всегда "employee" — D при `/auth/check`
  проверяет permission, но kind не отдаёт. Полная семантика kind (client/partner)
  для intake требует отдельного вызова D `/api/v1/auth/me`.

## Принятые решения

- Стек: Python 3.12, FastAPI, PostgreSQL 17, SQLAlchemy 2.0, Alembic.
- Контракт: `contracts/openapi.yaml` 0.5.0 — источник истины.
- Код: `modules/files/` (после интеграции `1b5ce39`).
- Сервис compose: `files`, порт 8080.
- Healthcheck: `/da/health` → `/health` (строгий, 503 при недоступности).
- Migrate: `/da/migrate apply` → `alembic upgrade head`.
- DB: `da_files` / schema `da_files`.
- Storage: `DA_FILES_ROOT=/data/files`, ключи `uploads/{sid}`, `permanent/{vid}`.
- ETag файла = `"<revision>"`; ETag версии = `"<sha256>"`.
- Ошибки: `Error {code, message, requestId, details?}` (requestId — валидный UUID).
- **Авторизация**: middleware `d_auth_middleware` вызывает D `/internal/v1/auth/check`
  с `X-Service-Token` (DA_INTERNAL_TOKEN) + `Authorization: Bearer`.
  Permission — из маппинга (method, path) → OpenAPI `x-required-permission`.
  objectId — из path, orderId — из query (для listFiles) или null.
  Ответ D: 200 {allowed, userId} → userId в request.state; allowed=false → 403;
  401 → 401; D недоступен → 503 (fail closed).
- **Membership**: `ensure_order_access(request, order_id)` — второй вызов D
  для конкретного файла (orderId из БД). Кэшируется в request.state.
  Вызывается в getFile, deleteFile, restoreFile, listVersions, getVersion,
  downloadVersion, restoreVersion, createUpload, appendUpload, completeUpload,
  assignIntake.
- **Dev-mode**: `DA_AUTH_DEV_MODE=true` — пропускать без Authorization
  (используется X-User-Id для отладки). По умолчанию false (prod — D-auth).
- **listFiles без orderId**: возвращает все файлы, если есть files.read.
  Фильтрация по доступным заказам для внешних — TODO (D не отдаёт список
  доступных orderId).


## Известные ограничения

- `GET /uploads/{id}` не отдаёт ETag (есть в контракте, не критично для MVP).
- Полнотекстовый поиск и OCR — вне MVP (B-12).
- Аудит-события пишутся в outbox, но не доставляются (воркер — TODO).