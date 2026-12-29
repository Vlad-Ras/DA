# Модуль B — файловая подсистема (DA Files)

Сервис хранения, выдачи и учёта производственных файлов типографии DA.
Реализует требования B-01 — B-20 из ТЗ 1.0 (MVP-часть).

## Стек

- Python 3.12, FastAPI 0.115, SQLAlchemy 2.0, Alembic
- PostgreSQL 17 (схема `da_files`, роль `da_files`/`da_files_migrate`)
- Локальное хранилище (`DA_FILES_ROOT`), ключи генерирует сервер
- Контракт: `contracts/openapi.yaml` 0.5.0

## Запуск локально

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows
pip install -r modules/files/requirements.txt

# миграции (нужен PostgreSQL с ролью da_files_migrate)
alembic -c modules/files/alembic.ini upgrade head

# сервер
cd modules
uvicorn files.main:app --host 127.0.0.1 --port 8080
```

Проверка: `curl.exe http://127.0.0.1:8080/health` → `{"status":"ok"}`

## Переменные окружения (compose)

| Переменная | Назначение |
|---|---|
| `DA_DB_HOST`, `DA_DB_PORT`, `DA_DB_NAME` | PostgreSQL |
| `DA_DB_USER`, `DA_DB_PASSWORD`, `DA_DB_SCHEMA` | роль и схема (`da_files`) |
| `DA_FILES_ROOT` | корень локального хранилища (`/data/files`) |
| `DA_FILE_QUOTA_BYTES` | общая квота (default 30 GiB) |
| `DA_AUTH_URL`, `DA_CORE_URL`, `DA_INTERNAL_TOKEN` | адреса и токен для D/A |

## Эндпоинты (16, по контракту)

### Uploads
| Метод | Путь | operationId |
|---|---|---|
| POST | `/api/v1/uploads` | createUpload |
| GET | `/api/v1/uploads/{id}` | getUpload |
| PATCH | `/api/v1/uploads/{id}` | appendUpload (Offset) |
| DELETE | `/api/v1/uploads/{id}` | cancelUpload |
| POST | `/api/v1/uploads/{id}/complete` | completeUpload |

### Files & versions
| Метод | Путь | operationId |
|---|---|---|
| GET | `/api/v1/files` | listFiles |
| GET | `/api/v1/files/{id}` | getFile |
| DELETE | `/api/v1/files/{id}` | deleteFile |
| POST | `/api/v1/files/{id}/restore` | restoreFile |
| GET | `/api/v1/files/{id}/versions` | listVersions |
| GET | `/api/v1/files/{id}/versions/{versionId}` | getVersion |
| GET | `/api/v1/files/{id}/versions/{versionId}/download` | downloadVersion |
| POST | `/api/v1/files/{id}/versions/{versionId}/restore` | restoreVersion |

### Intake
| Метод | Путь | operationId |
|---|---|---|
| GET | `/api/v1/intake` | listIntake |
| GET | `/api/v1/intake/{id}` | getIntake |
| PUT | `/api/v1/intake/{id}/assignment` | assignIntake |

## Ключевые инварианты

- **Загрузка по сессиям**: `POST /uploads` → `PATCH` кусками по 8 МиБ с `Upload-Offset` → `POST /complete`. Незавершённое не отображается.
- **Смещение**: при неверном `Upload-Offset` → `409` + `UploadOffsetConflict` с текущим offset.
- **Финализация идемпотентна**: повторный `/complete` на complete возвращает тот же результат.
- **Версии неизменяемы**: новая версия — новый `FileVersion`; restore версии создаёт новую запись, а не перезаписывает.
- **SHA-256** проверяется на сервере при complete; при расхождении — 422 и объект удаляется.
- **ETag** файла = `"<revision>"`; `If-Match` обязателен для `DELETE` и `restore` (нет → 428, не совпал → 412).
- **Range**: `download` поддерживает один диапазон (206), неверный → 416.
- **Удаление логическое**: `state="deleted"`, `revision += 1`; `restore` возвращает `active`.
- **Квоты**: при `POST /uploads` сумма pending-сессий + size ≤ `DA_FILE_QUOTA_BYTES` (иначе 507).
- **Ключи объектов**: `uploads/{session_id}`, `permanent/{version_id}`; генерирует сервер, пользовательские пути не используются.

## Аутентификация (dev)

Сейчас — `X-User-Id` (dev-заглушка, `modules/files/auth.py`). Реальная интеграция с D (`POST /internal/v1/auth/check` + `X-Service-Token` + `Bearer`) — в TODO.

## Структура

```
modules/files/
├── main.py            # FastAPI app, /health, middleware
├── config.py          # Settings (env)
├── db.py              # engine, SessionLocal, build_url (URL.create)
├── models.py          # SQLAlchemy: File, FileVersion, UploadSession, AuditOutbox
├── schemas.py         # Pydantic: Upload, File, Version, Error, ...
├── auth.py            # dev-auth (X-User-Id)
├── storage.py         # локальный backend: upload_key, permanent_key, iter_range
├── uploads.py         # /uploads (create/get/append/complete/cancel)
├── files_api.py       # /files + /versions + download (Range) + restore
├── intake_api.py      # /intake + assignment
├── audit.py           # record_audit → audit_outbox
├── alembic/           # миграция 0001_initial
├── bin/               # /da/health, /da/migrate
├── Dockerfile
└── requirements.txt
```

## Тесты

```bash
cd modules
pytest files/tests -q
```

Смоук-тесты покрывают: сборку приложения, регистрацию всех маршрутов, сериализацию схем.

## Что не сделано (TODO)

- **B-10 (полная)**: авторизация через D `/internal/v1/auth/check` — сейчас dev-auth по `X-User-Id`.
- **B-13**: импорт из почты — доп. функция, вне MVP.
- **B-04, B-05, B-11**: папки, массовые операции, предпросмотр — доп. функции.
- **B-16 (доставка)**: события пишутся в `audit_outbox`, фоновый воркер доставки в D не реализован.
- **B-17**: веб-компоненты — фронт делает команда A/C.
- **B-19/B-20**: резервное копирование — инфраструктурная зона (deploy/).
- **B-12 (расширенный)**: поиск по имени/типу/дате — не реализован; listFiles поддерживает только `orderId`, `deleted`, пагинацию.
- **Idempotency-Key**: в `restoreFile`/`restoreVersion` проверяется наличие заголовка (400), но полный dedup по ключу не реализован. Повтор по state — идемпотентен.

## Ссылки

- Контракт: `contracts/openapi.yaml` (0.5.0)
- ТЗ модуля B: `DA — ТЗ модуля B` (B-01 — B-20)
- Прогресс по коммитам: `PROGRESS.md`