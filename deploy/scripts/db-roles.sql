-- Run as the DA database owner in the selected database, never on a shared DB.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL password_encryption = 'scram-sha-256';
\getenv da_core_password DA_CORE_DB_PASSWORD
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', 'da_core', :'da_core_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'da_core') \gexec
\getenv da_core_migrate_password DA_CORE_MIGRATE_PASSWORD
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', 'da_core_migrate', :'da_core_migrate_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'da_core_migrate') \gexec
\getenv da_files_password DA_FILES_DB_PASSWORD
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', 'da_files', :'da_files_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'da_files') \gexec
\getenv da_files_migrate_password DA_FILES_MIGRATE_PASSWORD
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', 'da_files_migrate', :'da_files_migrate_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'da_files_migrate') \gexec
\getenv da_admin_password DA_ADMIN_DB_PASSWORD
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', 'da_admin', :'da_admin_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'da_admin') \gexec
\getenv da_admin_migrate_password DA_ADMIN_MIGRATE_PASSWORD
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', 'da_admin_migrate', :'da_admin_migrate_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'da_admin_migrate') \gexec
-- Refuse unexpectedly privileged accounts or cross-role memberships.
SELECT 1 / CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM pg_roles WHERE rolname IN ('da_core', 'da_core_migrate', 'da_files', 'da_files_migrate', 'da_admin', 'da_admin_migrate') AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls OR NOT rolcanlogin);
SELECT 1 / CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM pg_auth_members m JOIN pg_roles r ON r.oid IN (m.roleid, m.member) WHERE r.rolname IN ('da_core', 'da_core_migrate', 'da_files', 'da_files_migrate', 'da_admin', 'da_admin_migrate');
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SELECT format('GRANT CONNECT ON DATABASE %I TO da_core, da_core_migrate', current_database()) \gexec
CREATE SCHEMA IF NOT EXISTS da_core AUTHORIZATION da_core_migrate;
SELECT 1 / CASE WHEN count(*) = 1 THEN 1 ELSE 0 END FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='da_core' AND r.rolname='da_core_migrate';
REVOKE ALL ON SCHEMA da_core FROM PUBLIC, da_core, da_files, da_admin;
GRANT USAGE ON SCHEMA da_core TO da_core;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA da_core TO da_core;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA da_core TO da_core;
ALTER DEFAULT PRIVILEGES FOR ROLE da_core_migrate IN SCHEMA da_core GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO da_core;
ALTER DEFAULT PRIVILEGES FOR ROLE da_core_migrate IN SCHEMA da_core GRANT USAGE, SELECT ON SEQUENCES TO da_core;
SELECT format('ALTER ROLE da_core IN DATABASE %I SET search_path TO da_core, pg_catalog', current_database()) \gexec
SELECT format('ALTER ROLE da_core_migrate IN DATABASE %I SET search_path TO da_core, pg_catalog', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO da_files, da_files_migrate', current_database()) \gexec
CREATE SCHEMA IF NOT EXISTS da_files AUTHORIZATION da_files_migrate;
SELECT 1 / CASE WHEN count(*) = 1 THEN 1 ELSE 0 END FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='da_files' AND r.rolname='da_files_migrate';
REVOKE ALL ON SCHEMA da_files FROM PUBLIC, da_core, da_files, da_admin;
GRANT USAGE ON SCHEMA da_files TO da_files;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA da_files TO da_files;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA da_files TO da_files;
ALTER DEFAULT PRIVILEGES FOR ROLE da_files_migrate IN SCHEMA da_files GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO da_files;
ALTER DEFAULT PRIVILEGES FOR ROLE da_files_migrate IN SCHEMA da_files GRANT USAGE, SELECT ON SEQUENCES TO da_files;
SELECT format('ALTER ROLE da_files IN DATABASE %I SET search_path TO da_files, pg_catalog', current_database()) \gexec
SELECT format('ALTER ROLE da_files_migrate IN DATABASE %I SET search_path TO da_files, pg_catalog', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO da_admin, da_admin_migrate', current_database()) \gexec
CREATE SCHEMA IF NOT EXISTS admin_security AUTHORIZATION da_admin_migrate;
SELECT 1 / CASE WHEN count(*) = 1 THEN 1 ELSE 0 END FROM pg_namespace n JOIN pg_roles r ON n.nspowner=r.oid WHERE n.nspname='admin_security' AND r.rolname='da_admin_migrate';
REVOKE ALL ON SCHEMA admin_security FROM PUBLIC, da_core, da_files, da_admin;
GRANT USAGE ON SCHEMA admin_security TO da_admin;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA admin_security TO da_admin;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA admin_security TO da_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE da_admin_migrate IN SCHEMA admin_security GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO da_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE da_admin_migrate IN SCHEMA admin_security GRANT USAGE, SELECT ON SEQUENCES TO da_admin;
SELECT format('ALTER ROLE da_admin IN DATABASE %I SET search_path TO admin_security, pg_catalog', current_database()) \gexec
SELECT format('ALTER ROLE da_admin_migrate IN DATABASE %I SET search_path TO admin_security, pg_catalog', current_database()) \gexec
COMMIT;
