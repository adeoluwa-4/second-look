# db/migrations/

Numbered SQL migrations (`NNNN_name.sql`). Owner: Integration.

- Every file is idempotent and names no schema: `scripts/db_migrate.py --schema public|test`
  sets `search_path` and applies all files in order, in one transaction.
- `scripts/reset.py` drops and rebuilds the `test` schema only (O10).
- No column may hold image or audio data (MASTER_SPEC §10). `tests/db/` checks this, the
  idempotent shape, and that enums and length caps mirror the contracts, without a database.
