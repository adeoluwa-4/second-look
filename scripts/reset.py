"""Drop and re-create the ``test`` schema from db/migrations (M1-INT-03, O10).

    python scripts/reset.py            # same as --schema test
    python scripts/reset.py --schema test
    python scripts/reset.py --session-data --schema public --yes   # M2-INT-08

A full reset only ever touches the ``test`` schema: any other schema is refused before
connecting. ``--session-data`` keeps the schema, rooms and references and deletes
capture sessions, frames, sightings, conversations, searches and messages; it is
allowed on ``public`` (only with ``--yes``) and ``test``.
"""

from __future__ import annotations

import argparse
import sys

from db_migrate import SCHEMAS, run

RESETTABLE = "test"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", default=RESETTABLE)
    parser.add_argument(
        "--session-data",
        action="store_true",
        help="delete session data only (sessions, frames, sightings, conversations)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="confirm --session-data on public (the demo database)",
    )
    args = parser.parse_args(argv)
    if args.session_data:
        from seed import run_clear

        if args.schema not in SCHEMAS:
            print(f"refusing schema {args.schema!r}: allowed {', '.join(SCHEMAS)}", file=sys.stderr)
            raise SystemExit(2)
        if args.schema == "public" and not args.yes:
            print(
                "refusing to clear session data on public without --yes "
                "(deletes every session, sighting and conversation; rooms stay)",
                file=sys.stderr,
            )
            return 2
        return run_clear(args.schema)
    if args.schema != RESETTABLE:
        print(f"refusing to reset schema {args.schema!r}: only {RESETTABLE!r}", file=sys.stderr)
        return 2
    return run(RESETTABLE, reset=True)


if __name__ == "__main__":
    sys.exit(main())
