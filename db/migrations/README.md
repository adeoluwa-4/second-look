# db/migrations/

Numbered SQL migrations (`NNNN_name.sql`). Owner: Integration.

- Every file is idempotent and names no schema: `scripts/db_migrate.py --schema public|test`
  sets `search_path` and applies all files in order, in one transaction.
- `scripts/reset.py` drops and rebuilds the `test` schema only (O10).
- No column may hold image or audio data (MASTER_SPEC §10). `tests/db/` checks this, the
  idempotent shape, and that enums and length caps mirror the contracts, without a database.

## Files

- `0001_init.sql`: every table, enum, index, trigger and RLS switch (M1-INT-03).
- `0002_vision_ro_role.sql`: the role `secondlook_vision_ro` for the vision GPU worker (#58).
  It has LOGIN, SELECT on `room_references` and `reference_state`, USAGE on the schema,
  and a SELECT-only RLS policy on those two tables, and nothing else (not `rooms`). Roles are
  cluster-wide, and the grants and policies are per schema. **No password in the repo**:
  set it once in Supabase (SQL editor: `ALTER ROLE secondlook_vision_ro PASSWORD '...'`) and
  store the role's DSN as `VISION_DB_URL` in the Modal secret `second-look-vision-db`. Use
  the Supabase session pooler (port 5432) or a direct connection, not the transaction
  pooler (6543): the worker's REPEATABLE READ read needs one session (Ade on #58).
  On the session pooler (Supavisor) the DSN username is `secondlook_vision_ro.<project-ref>`,
  not the bare role name; a direct connection uses `secondlook_vision_ro` (Ali on #126).
  `tests/db/test_vision_ro_role.py` checks offline that it grants SELECT only.
- `0003_length_caps.sql`: CHECK caps on the two values the privacy audit (#118) found
  unbounded (#144). `schema_migrations.version` is 1 to 100 characters
  (`scripts/db_migrate.py` `VERSION_MAX_LENGTH`; a file name without `.sql`). Each element
  of `sightings.attributes`, `searches.attributes` and `messages.attributes` is 1 to 40
  characters (`ATTRIBUTE_MAX_LENGTH`) and not NULL, at most 3 per row (`MAX_ATTRIBUTES`),
  the same limits the `Attribute` contract type already validates. Each `ADD CONSTRAINT`
  is guarded by a `pg_constraint` lookup in the current schema, so re-runs are no-ops.
  Adding a constraint checks the rows already there: a row over a cap makes the run fail
  and roll back, leaving the schema unchanged. `tests/db/test_length_caps.py` checks the
  caps against the contracts and the seed data offline; its `db` test checks them on the
  `test` schema.
  Before applying it to `public` (a live action, logged on #157), this read-only query
  counts the rows that would make it fail; expect 0 for each:

  ```sql
  SELECT 'schema_migrations' AS t, count(*) FROM public.schema_migrations
   WHERE char_length(version) NOT BETWEEN 1 AND 100
  UNION ALL SELECT 'sightings', count(*) FROM public.sightings s
   WHERE cardinality(s.attributes) > 3 OR array_lower(s.attributes, 1) <> 1
      OR array_position(s.attributes, NULL) IS NOT NULL
      OR EXISTS (SELECT 1 FROM unnest(s.attributes) a WHERE char_length(a) NOT BETWEEN 1 AND 40)
  UNION ALL SELECT 'searches', count(*) FROM public.searches s
   WHERE cardinality(s.attributes) > 3 OR array_lower(s.attributes, 1) <> 1
      OR array_position(s.attributes, NULL) IS NOT NULL
      OR EXISTS (SELECT 1 FROM unnest(s.attributes) a WHERE char_length(a) NOT BETWEEN 1 AND 40)
  UNION ALL SELECT 'messages', count(*) FROM public.messages s
   WHERE cardinality(s.attributes) > 3 OR array_lower(s.attributes, 1) <> 1
      OR array_position(s.attributes, NULL) IS NOT NULL
      OR EXISTS (SELECT 1 FROM unnest(s.attributes) a WHERE char_length(a) NOT BETWEEN 1 AND 40);
  ```

  If a count is not 0, nothing is applied (the run rolls back); fix or delete those rows first.
