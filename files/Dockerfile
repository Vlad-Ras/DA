FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY files/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY files ./files

# Сервисные скрипты, ожидаемые compose (healthcheck и migrate).
COPY files/bin/health /da/health
COPY files/bin/migrate /da/migrate
RUN chmod 0755 /da/health /da/migrate

EXPOSE 8080

CMD ["uvicorn", "files.main:app", "--host", "0.0.0.0", "--port", "8080"]