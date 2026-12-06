"""Drop and re-create the ``test`` schema from db/migrations (M1-INT-03, O10).

    python scripts/reset.py            # same as --schema test
    python scripts/reset.py --schema test

Only ever touches the ``test`` schema: any other schema is refused before connecting.
"""

from __future__ import annotations

import argparse
import sys

from db_migrate import run

RESETTABLE = "test"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", default=RESETTABLE)
    args = parser.parse_args(argv)
    if args.schema != RESETTABLE:
        print(f"refusing to reset schema {args.schema!r}: only {RESETTABLE!r}", file=sys.stderr)
        return 2
    return run(RESETTABLE, reset=True)


if __name__ == "__main__":
    sys.exit(main())
