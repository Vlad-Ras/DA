"""Проверки реальной миграции, изоляции ролей и health в одноразовой БД."""
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg

def run(*args, env=None):
    subprocess.run(args, check=True, env=env)

def main():
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        pg = root / "pg"
        storage = root / "files"
        storage.mkdir()
        bindir = Path("/usr/lib/postgresql/17/bin")
        run(str(bindir / "initdb"), "-D", str(pg), "-A", "trust", "-U", "postgres")
        run(str(bindir / "pg_ctl"), "-D", str(pg), "-l", str(root / "pg.log"), "-o",
            "-h 127.0.0.1 -p 55439 -k " + work, "-w", "start")
        try:
            dsn = "host=127.0.0.1 port=55439 dbname=postgres"
            with psycopg.connect(dsn, user="postgres", autocommit=True) as db:
                db.execute("CREATE ROLE da_files_migrate LOGIN")
                db.execute("CREATE ROLE da_files LOGIN")
                db.execute("CREATE DATABASE da")
            dsn = dsn.replace("dbname=postgres", "dbname=da")
            with psycopg.connect(dsn, user="postgres", autocommit=True) as db:
                db.execute("REVOKE ALL ON DATABASE da FROM PUBLIC")
                db.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
                db.execute("CREATE SCHEMA da_files AUTHORIZATION da_files_migrate")
                db.execute("CREATE SCHEMA da_core")
                db.execute("CREATE TABLE da_core.private (value integer)")
                db.execute("GRANT CONNECT ON DATABASE da TO da_files, da_files_migrate")
                db.execute("GRANT USAGE ON SCHEMA da_files TO da_files")
                db.execute("ALTER DEFAULT PRIVILEGES FOR ROLE da_files_migrate IN SCHEMA da_files GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO da_files")
            env = dict(os.environ, DA_DB_HOST="127.0.0.1", DA_DB_PORT="55439", DA_DB_NAME="da",
                       DA_DB_SCHEMA="da_files", DA_DB_USER="da_files_migrate", DA_DB_PASSWORD="test:/@%#", DA_FILES_ROOT=str(storage))
            run("/da/migrate", "apply", env=env)
            run("/da/migrate", "apply", env=env)
            with psycopg.connect(dsn, user="da_files", autocommit=True) as db:
                tables = db.execute("SELECT tablename FROM pg_tables WHERE schemaname='da_files'").fetchall()
                assert {r[0] for r in tables} == {"files", "file_versions", "upload_sessions", "audit_outbox", "alembic_version"}, tables
                assert db.execute("SELECT version_num FROM da_files.alembic_version").fetchone()[0] == "0001_initial"
                try:
                    db.execute("SELECT * FROM da_core.private")
                    raise AssertionError("access to other module")
                except psycopg.errors.InsufficientPrivilege:
                    pass
            os.environ.update(env, DA_DB_USER="da_files")
            from files.main import health, app
            from starlette.requests import Request
            request = Request({"type": "http", "headers": []})
            request.state.request_id = str(uuid4())
            assert health(request) == {"status": "ok"}
            with patch("files.main.os.access", return_value=False):
                result = health(request)
                assert result.status_code == 503 and request.state.request_id.encode() in result.body
            with patch("files.main.engine.connect", side_effect=RuntimeError("test")):
                assert health(request).status_code == 503
            routes = [r for r in app.routes if r.path.startswith("/api/v1/")]
            assert len(routes) == 16
            print("PASS: real PostgreSQL migrations (repeat), isolation, health, 16 routes present (business implementation not tested)")
        finally:
            run(str(bindir / "pg_ctl"), "-D", str(pg), "-m", "immediate", "-w", "stop")
if __name__ == "__main__":
    main()
