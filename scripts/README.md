# scripts/

Seed, reset and helper scripts. Owner: Integration. Run from the repo root.

- `db_migrate.py --schema public|test`: apply `db/migrations/` (reads DATABASE_URL from settings; never prints it).
- `reset.py`: drop and re-apply the `test` schema; refuses any other schema.
- `seed.py --schema test|public`: demo rooms (Kitchen, Living room, Bedroom), one closed session, one completed frame per sighting, and sightings for the demo items (MASTER_SPEC §13.1: keys, wallet, red and black glasses, two look-alike remotes, mug, phone). Fixed IDs: a re-run replaces the seed rows; rooms are upserted, never deleted. Synthetic data only. Run it on an empty or reset database: rooms are matched by their fixed IDs, not by name, so a "Kitchen" already created in the app gets a second "Kitchen".
- `reset.py --session-data --schema test|public [--yes]`: delete sessions, frames, sightings, conversations, searches and messages; rooms and references stay. On `public` it refuses without `--yes`.
