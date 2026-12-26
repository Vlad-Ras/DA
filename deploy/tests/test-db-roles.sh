#!/usr/bin/env bash
# Run only against a disposable DA PostgreSQL container, never the deployed DB.
set -Eeuo pipefail
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
name="da-role-check-$$"
image="${DA_TEST_POSTGRES_IMAGE:-postgres:17-bookworm}"
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker run -d --name "$name" --network none --memory 384m --cpus .5 \
  -e POSTGRES_DB=da -e POSTGRES_USER=da -e POSTGRES_PASSWORD=fixture_admin_password \
  -e DA_CORE_DB_PASSWORD=fixture_core_password -e DA_CORE_MIGRATE_PASSWORD=fixture_core_migrate \
  -e DA_FILES_DB_PASSWORD=fixture_files_password -e DA_FILES_MIGRATE_PASSWORD=fixture_files_migrate \
  -e DA_ADMIN_DB_PASSWORD=fixture_admin_runtime -e DA_ADMIN_MIGRATE_PASSWORD=fixture_admin_migrate \
  "$image" >/dev/null

for _ in {1..60}; do
  docker exec "$name" pg_isready -h 127.0.0.1 -U da -d da >/dev/null 2>&1 && break
  sleep 1
done

sql() { docker exec -i "$name" psql -X -q -v ON_ERROR_STOP=1 -U da -d da "$@"; }

sql < "$dir/scripts/db-roles.sql"
sql < "$dir/scripts/db-roles.sql"

sql -c 'SET ROLE da_core_migrate; CREATE TABLE da_core.probe(id integer primary key);'
sql -c 'SET ROLE da_files_migrate; CREATE TABLE da_files.probe(id integer primary key);'
sql -c 'SET ROLE da_admin_migrate; CREATE TABLE admin_security.probe(id integer primary key);'

sql -c 'SET ROLE da_core; INSERT INTO da_core.probe VALUES(1); SELECT * FROM da_core.probe;'
sql -c 'SET ROLE da_admin; INSERT INTO admin_security.probe VALUES(1); SELECT * FROM admin_security.probe;'

for statement in \
  'SET ROLE da_core; CREATE TABLE da_core.denied(id int)' \
  'SET ROLE da_core; SELECT * FROM da_files.probe' \
  'SET ROLE da_core; SELECT * FROM admin_security.probe' \
  'SET ROLE da_core_migrate; CREATE TABLE da_files.denied(id int)' \
  'SET ROLE da_files; SELECT * FROM da_core.probe' \
  'SET ROLE da_admin; SELECT * FROM da_core.probe' \
  'SET ROLE da_admin; CREATE TABLE admin_security.denied(id int)' \
  'SET ROLE da_admin; SELECT * FROM da_admin.probe'; do
  if sql -c "$statement" >/dev/null 2>&1; then
    echo "Permission unexpectedly granted: $statement"
    exit 1
  fi
done

docker exec -e PGPASSWORD=fixture_core_password "$name" \
  psql -h 127.0.0.1 -U da_core -d da -Atc 'select id from da_core.probe' |
  grep -qx 1

echo 'PASS: separate login, schema, runtime DML, migration DDL, denied cross-module and runtime DDL'