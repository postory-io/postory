-- ===========================================================================
-- create_app_role.sql — least-privileged Postgres login role for the runtime app
--
-- An app that logs in as the cluster superuser turns any SQL injection into
-- command execution. This script creates a role that can do everything the
-- *running* app does and nothing else — no COPY TO PROGRAM, no pg_read_file(),
-- no CREATE, no ALTER ROLE, no BYPASSRLS.
--
-- It deliberately CANNOT run migrations: those run as the database owner.
--
-- RUN AS: the database OWNER (often the cluster superuser).
-- IDEMPOTENT: safe to run repeatedly. Rerunning without -v app_password leaves an
-- existing password untouched.
--
--   psql -U <owner> -d <database> -v ON_ERROR_STOP=1 \
--        -v app_password='<strong-password>' \
--        -f back/scripts/create_app_role.sql
--
-- Variables:
--   app_password  login password    required on first run, optional afterwards
--   app_role      role name         default: postory_app
--   app_schema    schema to grant   default: public
--   owner_role    role that owns the tables and runs alembic
--                                   default: the connected user
-- ===========================================================================

\if :{?app_role}
\else
  \set app_role postory_app
\endif

\if :{?app_schema}
\else
  \set app_schema public
\endif

\if :{?owner_role}
\else
  \set owner_role :USER
\endif

\echo '--- create_app_role.sql'
\echo '    database  :' :DBNAME
\echo '    app role  :' :app_role
\echo '    schema    :' :app_schema
\echo '    owner role:' :owner_role
\echo ''

-- ---------------------------------------------------------------------------
-- 1. The role.
--
-- Every attribute is spelled out negatively on purpose, so rerunning the script
-- also *converges* a role someone previously created with more power:
--   NOSUPERUSER   closes COPY ... TO PROGRAM and pg_read_file() — the two things
--                 that turn a SQL injection into command execution.
--   NOCREATEDB/NOCREATEROLE  stop it provisioning around its own limits.
--   NOBYPASSRLS   keeps row-level security meaningful if it is ever adopted.
--   NOREPLICATION no physical/logical replication stream (= no full DB copy).
-- INHERIT is left at the default so an operator can add `pg_signal_backend`
-- membership later (see the restore section of the doc) and have it take effect.
-- ---------------------------------------------------------------------------
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_role') AS role_exists \gset

\if :role_exists
  \echo 'role already exists — converging attributes'
  ALTER ROLE :"app_role" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                              NOREPLICATION NOBYPASSRLS INHERIT;
  \if :{?app_password}
    ALTER ROLE :"app_role" WITH PASSWORD :'app_password';
    \echo 'password rotated'
  \else
    \echo 'no -v app_password given — password left unchanged'
  \endif
\else
  \if :{?app_password}
  \else
    DO $guard$ BEGIN
      RAISE EXCEPTION
        'app_password is required on first run: psql ... -v app_password=''...''';
    END $guard$;
  \endif
  CREATE ROLE :"app_role" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                               NOREPLICATION NOBYPASSRLS INHERIT
                               PASSWORD :'app_password';
  \echo 'role created'
\endif

-- ---------------------------------------------------------------------------
-- 2. Database + schema.
--
-- USAGE on the schema, NOT CREATE. Without CREATE the role cannot add tables,
-- indexes, views or functions to the schema, which is what keeps a hypothetical
-- SQL injection a data problem instead of a persistence / lateral-movement one.
--
-- The one cost of withholding CREATE: google-adk's DatabaseSessionService
-- self-creates its five chat tables at runtime (they are NOT in Alembic). They
-- must be pre-created by the owner —
--   python back/scripts/adk_bootstrap_tables.py --url <owner DSN>
-- which is verified by the last check at the bottom of this script.
-- ---------------------------------------------------------------------------
GRANT CONNECT ON DATABASE :"DBNAME" TO :"app_role";
GRANT USAGE ON SCHEMA :"app_schema" TO :"app_role";

-- ---------------------------------------------------------------------------
-- 3. DML on everything that exists today.
--
-- SELECT/INSERT/UPDATE/DELETE only. No TRUNCATE (nothing in back/app or
-- back/tests issues one), no REFERENCES, no TRIGGER.
--
-- SELECT on every table is also exactly what the db_backup Celery task needs:
-- pg_dump connects with DATABASE_URL and only requires read + ACCESS SHARE locks,
-- both carried by SELECT. Verified locally for both the "full" and "kb" scopes.
-- ---------------------------------------------------------------------------
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA :"app_schema" TO :"app_role";

-- USAGE covers nextval() — every SERIAL PK (ai_models, languages, modes,
-- social_media_platforms). SELECT covers currval()/lastval().
-- UPDATE (setval) is deliberately withheld: only a restore needs it, and restores
-- run as the owner.
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA :"app_schema" TO :"app_role";

-- ---------------------------------------------------------------------------
-- 4. Default privileges — so tomorrow's migration is covered without a rerun.
--
-- ALTER DEFAULT PRIVILEGES is keyed on the role that CREATES the object, not on
-- the grantee. It must therefore name the role that runs `alembic upgrade heads`.
-- If migrations ever move to a different role, add a second FOR ROLE clause for
-- it or every new table lands invisible to the app.
-- ---------------------------------------------------------------------------
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_role" IN SCHEMA :"app_schema"
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_role";

ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_role" IN SCHEMA :"app_schema"
  GRANT USAGE, SELECT ON SEQUENCES TO :"app_role";

-- ===========================================================================
-- 5. Verification. Read-only; nothing below changes state.
-- ===========================================================================
\echo ''
\echo '--- role attributes: super/createdb/createrole/bypassrls/replication must all be f'
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls,
       rolreplication, rolcanlogin
FROM pg_roles WHERE rolname = :'app_role';

\echo ''
\echo '--- tables WITHOUT full DML for the app role (must be 0 rows)'
-- `OFFSET 0` is an optimisation fence: without it the planner is free to run
-- has_*_privilege() before the relkind filter, and those functions ERROR when
-- handed an index oid.
SELECT r.relname
FROM (
  SELECT c.oid, c.relname
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = :'app_schema' AND c.relkind IN ('r', 'p')
  OFFSET 0
) r
WHERE NOT (
      has_table_privilege(:'app_role', r.oid, 'SELECT')
  AND has_table_privilege(:'app_role', r.oid, 'INSERT')
  AND has_table_privilege(:'app_role', r.oid, 'UPDATE')
  AND has_table_privilege(:'app_role', r.oid, 'DELETE')
)
ORDER BY 1;

\echo ''
\echo '--- sequences WITHOUT usage for the app role (must be 0 rows)'
SELECT s.relname
FROM (
  SELECT c.oid, c.relname
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = :'app_schema' AND c.relkind = 'S'
  OFFSET 0
) s
WHERE NOT has_sequence_privilege(:'app_role', s.oid, 'USAGE')
ORDER BY 1;

\echo ''
\echo '--- can_create_in_schema must be f, can_use_schema must be t'
SELECT has_schema_privilege(:'app_role', :'app_schema', 'CREATE') AS can_create_in_schema,
       has_schema_privilege(:'app_role', :'app_schema', 'USAGE')  AS can_use_schema;

\echo ''
\echo '--- ADK chat tables: all five must be present (the app role cannot create them)'
SELECT t.name,
       to_regclass(format('%I.%I', :'app_schema', t.name)) IS NOT NULL AS present
FROM (VALUES ('sessions'), ('events'), ('app_states'), ('user_states'),
             ('adk_internal_metadata')) AS t(name)
ORDER BY 1;

\echo ''
\echo 'done — if any check above is wrong, do NOT switch DATABASE_URL yet.'
