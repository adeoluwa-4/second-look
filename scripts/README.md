# scripts/

Seed, reset and helper scripts. Owner: Integration. Run from the repo root.

- `db_migrate.py --schema public|test`: apply `db/migrations/` (reads DATABASE_URL from settings; never prints it).
- `reset.py`: drop and re-apply the `test` schema; refuses any other schema.
