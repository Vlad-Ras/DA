FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY modules/files/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY modules/files/ ./files/
RUN chmod -R a+rX /app/files
COPY --chmod=755 modules/files/bin/health /da/health
COPY --chmod=755 modules/files/bin/migrate /da/migrate
EXPOSE 8080
CMD ["uvicorn", "files.main:app", "--host", "0.0.0.0", "--port", "8080"]

FROM postgres:17-bookworm@sha256:b05ed042e6779f57c6a9b67eb475035c254a7ac8b6dfb1280491aa5bd83da3b8 AS test
COPY --from=runtime /usr/local /usr/local
COPY --from=runtime /app /app
COPY --from=runtime /da /da
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER postgres
ENTRYPOINT []
CMD ["python", "-m", "files.tests.integration"]
