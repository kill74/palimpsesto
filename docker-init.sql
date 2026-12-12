-- Only enable pgvector; schema is managed by Alembic.
CREATE EXTENSION IF NOT EXISTS vector;
-- knowledge-time exclusion constraint (ADR 0002)
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- WP1: PostgreSQL row-level security + separated roles (nothing pushed;
-- dev passwords are dev-only; production supplies real secrets).
-- Bootstrap superuser (POSTGRES_USER) is admin-only and NOT used by app/migrator.

-- RLS bypass membership (NOLOGIN). Members: `migrator`, explicit admins.
-- `app` is NOT a member and cannot self-grant membership.
CREATE ROLE rls_bypass NOLOGIN;

-- Migrations run as `migrator`: non-superuser, no BYPASSRLS, but rls_bypass
-- member so Alembic can manage schema + re-apply RLS policies.
CREATE ROLE migrator LOGIN PASSWORD 'migrator_dev' NOSUPERUSER NOBYPASSRLS IN ROLE rls_bypass;

-- Application runs as `app`: non-superuser, no BYPASSRLS, NOT rls_bypass.
CREATE ROLE app LOGIN PASSWORD 'app_dev' NOSUPERUSER NOBYPASSRLS;

GRANT CONNECT ON DATABASE palimpsesto TO migrator, app;
GRANT USAGE ON SCHEMA public TO migrator, app;
GRANT CREATE ON SCHEMA public TO migrator;  -- Alembic creates tables as migrator

-- `app` reads/writes data (never DDL); tables are owned by `migrator`.
-- Least privilege: GRANT ALL would include TRUNCATE, which bypasses
-- RLS entirely (one TRUNCATE ... CASCADE would wipe every tenant).
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO app;
-- Cover tables that already exist if this runs after migrations:
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app;
-- Cover tables that already exist if this runs after migrations:
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app;
