"""Apply db/migrations/*.sql to one schema (M1-INT-03, MASTER_SPEC §6.3, O10).

    python scripts/db_migrate.py --schema test
    python scripts/db_migrate.py --schema public

DATABASE_URL comes from the project settings (environment, then a local ``.env``);
it is never printed. Every migration is idempotent and is applied on every run, in
file-name order, inside one transaction per run: a failure leaves the schema unchanged.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "db" / "migrations"
SCHEMAS = ("public", "test")
# schema_migrations.version holds a file name without ".sql"; 0003 caps it at this length.
VERSION_MAX_LENGTH = 100


def migration_files(directory: Path = MIGRATIONS_DIR) -> list[Path]:
    return sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql"))


def check_schema(schema: str, allowed: tuple[str, ...] = SCHEMAS) -> str:
    if schema not in allowed:
        raise SystemExit(f"refusing schema {schema!r}: allowed {', '.join(allowed)}")
    return schema


def database_url() -> str:
    """The DATABASE_URL secret from settings. Exits (without echoing values) if unset."""
    from secondlook_shared.config import SettingsError, load_settings

    try:
        settings = load_settings()
    except SettingsError as exc:  # message names settings, never values
        raise SystemExit(str(exc)) from None
    if settings.database_url is None:
        raise SystemExit("DATABASE_URL is not set (environment or .env)")
    return settings.database_url.get_secret_value()


def redact(message: str, secret: str) -> str:
    """Drop the URL and its password from a driver message, just in case."""
    from urllib.parse import urlsplit

    out = message.replace(secret, "<DATABASE_URL>")
    password = urlsplit(secret).password
    if password:
        out = out.replace(password, "<password>")
    return out


def connect(url: str):
    import psycopg

    # prepare_threshold=None: no server-side prepared statements (pooler-safe).
    # autocommit: transactions are explicit (conn.transaction()) below.
    return psycopg.connect(url, autocommit=True, prepare_threshold=None, connect_timeout=15)


def apply_migrations(conn, schema: str) -> list[str]:
    """Create ``schema`` if needed and apply every migration to it. Returns its tables."""
    from psycopg import sql

    check_schema(schema)
    with conn.transaction():
        conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        for path in migration_files():
            # No parameters: psycopg sends the file as one simple query (many statements).
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT DO NOTHING",
                (path.stem,),
            )
            print(f"  applied {path.name}")
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = %s AND table_type = 'BASE TABLE' ORDER BY table_name",
        (schema,),
    ).fetchall()
    return [r[0] for r in rows]


def run(schema: str, *, reset: bool = False) -> int:
    """Connect, optionally drop ``schema`` (test only), apply migrations, report tables."""
    check_schema(schema)
    if reset and schema != "test":
        raise SystemExit("refusing to reset any schema but test")
    url = database_url()
    # The driver is imported only after the safety checks, so they run without the api extra.
    import psycopg
    from psycopg import sql

    try:
        with connect(url) as conn:
            if reset:
                with conn.transaction():
                    conn.execute(
                        sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
                    )
                print(f"schema {schema}: dropped")
            print(f"schema {schema}: applying {len(migration_files())} migration(s)")
            tables = apply_migrations(conn, schema)
    except psycopg.Error as exc:
        first_line = (str(exc).strip().splitlines() or [""])[0]
        print(f"error: {type(exc).__name__}: {redact(first_line, url)}", file=sys.stderr)
        return 1
    print(f"schema {schema}: ok, {len(tables)} tables: {', '.join(tables)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", required=True, choices=SCHEMAS)
    args = parser.parse_args(argv)
    return run(args.schema)


if __name__ == "__main__":
    sys.exit(main())
