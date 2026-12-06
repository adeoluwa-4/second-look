# scripts/

Seed, reset and helper scripts. Owner: Integration. Run from the repo root.

- `db_migrate.py --schema public|test`: apply `db/migrations/` (reads DATABASE_URL from settings; never prints it).
- `reset.py`: drop and re-apply the `test` schema; refuses any other schema.
- `tracker_counts.py --check|--write`: recompute the §1 progress rows of `docs/design-v1/TASK_TRACKER.md` from the task rows. Don't hand-edit the progress rows; run `python scripts/tracker_counts.py --write` (it also resolves merge conflicts inside those tables). CI runs `--check`.
