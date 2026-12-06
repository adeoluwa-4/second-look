-- 0003_length_caps.sql: length caps on schema_migrations.version and on each attribute (#144).
--
-- The privacy audit (#118) found two unbounded text values: the migration version and the
-- elements of the three attributes arrays (0001 caps how many attributes, not how long each
-- one is). These CHECKs mirror the limits the code already validates, never below them:
--   - each attribute: 1 to ATTRIBUTE_MAX_LENGTH (40) characters, no NULL elements, at most
--     MAX_ATTRIBUTES (3) per row (shared/secondlook_shared/contracts/_base.py, the
--     `Attribute` type used by ParsedQuestion and AssistantResponse; MASTER_SPEC §6/§7.3);
--   - schema_migrations.version: 1 to 100 characters (scripts/db_migrate.py
--     VERSION_MAX_LENGTH; the version is a migration file name without ".sql").
--
-- CHECK constraints rather than varchar(n): same rule, no column type change, and the
-- element check needs an expression anyway. Elements are checked by subscript (a CHECK
-- cannot hold a subquery); CASE fixes the evaluation order so no branch ever yields NULL,
-- which a CHECK would let through.
--
-- Names no schema, like 0001 and 0002: scripts/db_migrate.py sets search_path. Idempotent:
-- each ADD CONSTRAINT is guarded by a pg_constraint lookup in the current schema, so a
-- second run is a no-op. Adding a constraint validates existing rows; a row over a cap
-- makes db_migrate fail and roll back the whole run, leaving the schema unchanged.

-- Refuse to run without a target schema (search_path not set or schema missing).
DO $$
BEGIN
    IF current_schema() IS NULL OR current_schema() IN ('pg_catalog', 'information_schema') THEN
        RAISE EXCEPTION 'set search_path to the target schema (public or test) first';
    END IF;
END
$$;

-- schema_migrations.version: a migration file name, 1 to 100 characters.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid
                   JOIN pg_namespace n ON n.oid = r.relnamespace
                   WHERE c.conname = 'schema_migrations_version_length'
                     AND r.relname = 'schema_migrations' AND n.nspname = current_schema()) THEN
        ALTER TABLE schema_migrations ADD CONSTRAINT schema_migrations_version_length
            CHECK (char_length(version) BETWEEN 1 AND 100);
    END IF;
END
$$;

-- sightings.attributes: each element 1 to 40 characters, not NULL; at most 3.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid
                   JOIN pg_namespace n ON n.oid = r.relnamespace
                   WHERE c.conname = 'sightings_attribute_length'
                     AND r.relname = 'sightings' AND n.nspname = current_schema()) THEN
        ALTER TABLE sightings ADD CONSTRAINT sightings_attribute_length CHECK (CASE
            WHEN cardinality(attributes) = 0 THEN true
            WHEN array_ndims(attributes) <> 1 OR array_lower(attributes, 1) <> 1
                 OR cardinality(attributes) > 3 THEN false
            ELSE coalesce(char_length(attributes[1]) BETWEEN 1 AND 40, false)
                 AND (cardinality(attributes) < 2 OR coalesce(char_length(attributes[2]) BETWEEN 1 AND 40, false))
                 AND (cardinality(attributes) < 3 OR coalesce(char_length(attributes[3]) BETWEEN 1 AND 40, false))
        END);
    END IF;
END
$$;

-- searches.attributes: same rule.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid
                   JOIN pg_namespace n ON n.oid = r.relnamespace
                   WHERE c.conname = 'searches_attribute_length'
                     AND r.relname = 'searches' AND n.nspname = current_schema()) THEN
        ALTER TABLE searches ADD CONSTRAINT searches_attribute_length CHECK (CASE
            WHEN cardinality(attributes) = 0 THEN true
            WHEN array_ndims(attributes) <> 1 OR array_lower(attributes, 1) <> 1
                 OR cardinality(attributes) > 3 THEN false
            ELSE coalesce(char_length(attributes[1]) BETWEEN 1 AND 40, false)
                 AND (cardinality(attributes) < 2 OR coalesce(char_length(attributes[2]) BETWEEN 1 AND 40, false))
                 AND (cardinality(attributes) < 3 OR coalesce(char_length(attributes[3]) BETWEEN 1 AND 40, false))
        END);
    END IF;
END
$$;

-- messages.attributes: same rule.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid
                   JOIN pg_namespace n ON n.oid = r.relnamespace
                   WHERE c.conname = 'messages_attribute_length'
                     AND r.relname = 'messages' AND n.nspname = current_schema()) THEN
        ALTER TABLE messages ADD CONSTRAINT messages_attribute_length CHECK (CASE
            WHEN cardinality(attributes) = 0 THEN true
            WHEN array_ndims(attributes) <> 1 OR array_lower(attributes, 1) <> 1
                 OR cardinality(attributes) > 3 THEN false
            ELSE coalesce(char_length(attributes[1]) BETWEEN 1 AND 40, false)
                 AND (cardinality(attributes) < 2 OR coalesce(char_length(attributes[2]) BETWEEN 1 AND 40, false))
                 AND (cardinality(attributes) < 3 OR coalesce(char_length(attributes[3]) BETWEEN 1 AND 40, false))
        END);
    END IF;
END
$$;
