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
