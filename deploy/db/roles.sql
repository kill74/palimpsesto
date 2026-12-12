-- Production database roles (review before running; run as an admin role).
-- Passwords are supplied as psql variables and are NEVER committed:
--   psql -v app_password="'<secret>'" -v migrator_password="'<secret>'" \
--        -f deploy/db/roles.sql
-- app: application role (NOSUPERUSER, NOBYPASSRLS, NOT a member of rls_bypass).
-- migrator: migrations only (owns the schema, member of rls_bypass).
-- rls_bypass: NOLOGIN; members bypass RLS (migrator + explicit admins only).

CREATE ROLE rls_bypass NOLOGIN;
CREATE ROLE migrator LOGIN NOSUPERUSER NOBYPASSRLS IN ROLE rls_bypass;
CREATE ROLE app LOGIN NOSUPERUSER NOBYPASSRLS;

ALTER ROLE migrator PASSWORD :'migrator_password';
ALTER ROLE app PASSWORD :'app_password';

GRANT CONNECT ON DATABASE palimpsesto TO migrator, app;
GRANT USAGE ON SCHEMA public TO migrator, app;
GRANT CREATE ON SCHEMA public TO migrator;
-- Least privilege: GRANT ALL would include TRUNCATE, which bypasses RLS.
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app;
ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO app;
-- Cover tables that already exist if this runs after migrations:
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app;
-- Cover tables that already exist if this runs after migrations:
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app;

-- Verify: app must NOT be able to bypass RLS.
--   SELECT pg_has_role('app', 'rls_bypass', 'member');  -- must be false
