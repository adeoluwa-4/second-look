-- Read-only role for the GPU vision worker (#58, Option A; MASTER_SPEC §5.2 P3, §6.1).
--
-- The worker reads the room reference vectors itself, only when a frame's refs_version is
-- newer than the version it has loaded: refs_version from reference_state and the vectors
-- from room_references, in one REPEATABLE READ transaction (Ali on #58). SELECT on those two
-- tables and nothing else; not rooms (room IDs are in room_references). The backend stays
-- the only writer.
--
-- No password here. Chipo sets it in Supabase (ALTER ROLE ... PASSWORD, never committed)
-- and puts the role's DSN in the Modal secret second-look-vision-db (VISION_DB_URL). Until
-- then the role exists but cannot log in with a password.
--
-- Roles are cluster-wide, grants and policies are per schema: like 0001, this file names no
-- schema, so `scripts/db_migrate.py --schema public|test` applies it to either. Idempotent.
-- tests/db/test_vision_ro_role.py checks that it grants SELECT (and schema USAGE) only.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'secondlook_vision_ro') THEN
        CREATE ROLE secondlook_vision_ro
            LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
            CONNECTION LIMIT 4;
    END IF;
END
$$;

-- Belt and braces: every session of this role is read-only and short.
ALTER ROLE secondlook_vision_ro SET default_transaction_read_only = on;
ALTER ROLE secondlook_vision_ro SET statement_timeout = '5s';

-- USAGE on the target schema (whichever db_migrate set as search_path).
DO $$
BEGIN
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO secondlook_vision_ro', current_schema());
END
$$;

GRANT SELECT ON room_references, reference_state TO secondlook_vision_ro;

-- Row level security is on for every table with no policies (0001), so a role that is not
-- the table owner sees no rows. Let this role read all rows of these two tables only.
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['room_references', 'reference_state'] LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_policies
            WHERE schemaname = current_schema()
              AND tablename = t
              AND policyname = 'vision_ro_select'
        ) THEN
            EXECUTE format(
                'CREATE POLICY vision_ro_select ON %I FOR SELECT TO secondlook_vision_ro USING (true)',
                t
            );
        END IF;
    END LOOP;
END
$$;
