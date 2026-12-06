"""Seed demo rooms and sightings (M2-INT-08, MASTER_SPEC §12.1 "seeded typed recall", §13.1).

    python scripts/seed.py --schema test
    python scripts/seed.py --schema public

Writes three rooms, one closed capture session, one completed frame per sighting and
the sightings for the demo item list (keys, wallet, two glasses, two look-alike
remotes, mug, phone). Times are relative to now, so answers sound recent.

Synthetic data only (§12.3): no images, no references, no real household. IDs are
fixed, so a re-run replaces the earlier seed rows instead of adding more; rooms are
upserted by id and never deleted. Everything runs in one transaction.

DATABASE_URL comes from settings (environment, then ``.env``) and is never printed.
To clear session data (sessions, frames, sightings, conversations) use
``python scripts/reset.py --session-data --schema <s>``.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

from db_migrate import SCHEMAS, check_schema, connect, database_url, redact

_NS = uuid5(NAMESPACE_URL, "secondlook/seed/v1")
SEED_MODEL = "seed"


def seed_id(name: str) -> UUID:
    """Stable UUID with version-4 bits, so it validates as the contracts' UUID4."""
    return UUID(bytes=uuid5(_NS, name).bytes, version=4)


def location_norm(location: str) -> str:
    """Merge key: lowercased, single-spaced (§7.6.5 "normalized location")."""
    return " ".join(location.lower().split())


@dataclass(frozen=True)
class SeedRoom:
    room_id: UUID
    name: str


@dataclass(frozen=True)
class SeedSession:
    session_id: UUID
    started_at: datetime
    ended_at: datetime


@dataclass(frozen=True)
class SeedFrame:
    frame_id: UUID
    session_id: UUID
    captured_at: datetime


@dataclass(frozen=True)
class SeedSighting:
    sighting_id: UUID
    frame_id: UUID
    last_frame_id: UUID
    item: str
    detail: str | None
    attributes: tuple[str, ...]
    room_id: UUID | None
    room_tentative: bool
    location: str
    location_norm: str
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True)
class SeedPlan:
    rooms: tuple[SeedRoom, ...]
    session: SeedSession
    frames: tuple[SeedFrame, ...]
    sightings: tuple[SeedSighting, ...]


ROOMS = ("Kitchen", "Living room", "Bedroom")

# (key, item, detail, attributes, room, tentative, location, minutes ago)
DEMO: tuple[tuple[str, str, str | None, tuple[str, ...], str | None, bool, str, int], ...] = (
    (
        "keys",
        "keys",
        "with a silver ring",
        ("silver",),
        "Kitchen",
        False,
        "on the counter by the fridge",
        25,
    ),
    ("wallet", "wallet", "brown leather", ("brown",), "Bedroom", False, "on the nightstand", 40),
    (
        "glasses-red",
        "glasses",
        "with red frames",
        ("red",),
        "Living room",
        False,
        "on the side table",
        55,
    ),
    (
        "glasses-black",
        "glasses",
        "with black frames",
        ("black",),
        "Bedroom",
        True,
        "next to the lamp",
        12,
    ),
    (
        "remote-black",
        "remote",
        "black with red power button",
        ("black",),
        "Living room",
        False,
        "on the couch",
        8,
    ),
    ("remote-silver", "remote", "silver", ("silver",), "Living room", False, "on the TV stand", 30),
    ("mug", "mug", "blue", ("blue",), "Kitchen", False, "in the sink", 50),
    ("phone", "phone", None, (), None, False, "on the hallway shelf by the door", 18),
)


def build_plan(now: datetime) -> SeedPlan:
    """The seed rows for ``now`` (timezone-aware). IDs never depend on ``now``."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    rooms = tuple(SeedRoom(seed_id(f"room/{name}"), name) for name in ROOMS)
    room_ids = {r.name: r.room_id for r in rooms}
    oldest = max(d[-1] for d in DEMO)
    session = SeedSession(
        session_id=seed_id("session/1"),
        started_at=now - timedelta(minutes=oldest + 1),
        ended_at=now - timedelta(minutes=1),
    )
    frames: list[SeedFrame] = []
    sightings: list[SeedSighting] = []
    for key, item, detail, attributes, room, tentative, location, ago in DEMO:
        seen = now - timedelta(minutes=ago)
        frame = SeedFrame(seed_id(f"frame/{key}"), session.session_id, seen)
        frames.append(frame)
        sightings.append(
            SeedSighting(
                sighting_id=seed_id(f"sighting/{key}"),
                frame_id=frame.frame_id,
                last_frame_id=frame.frame_id,
                item=item,
                detail=detail,
                attributes=attributes,
                room_id=room_ids[room] if room else None,
                room_tentative=tentative,
                location=location,
                location_norm=location_norm(location),
                first_seen_at=seen,
                last_seen_at=seen,
            )
        )
    return SeedPlan(rooms, session, tuple(frames), tuple(sightings))


# ---------------------------------------------------------------- SQL (schema-neutral)

DELETE_SEED_SIGHTINGS_SQL = """
DELETE FROM sightings
WHERE sighting_id = ANY(%(sighting_ids)s) OR frame_id = ANY(%(frame_ids)s)
   OR last_frame_id = ANY(%(frame_ids)s)
"""
DELETE_SEED_FRAMES_SQL = "DELETE FROM frames WHERE frame_id = ANY(%(frame_ids)s)"
DELETE_SEED_SESSION_SQL = "DELETE FROM capture_sessions WHERE session_id = %(session_id)s"
INSERT_ROOM_SQL = """
INSERT INTO rooms (room_id, name) VALUES (%(room_id)s, %(name)s)
ON CONFLICT (room_id) DO UPDATE SET name = EXCLUDED.name, updated_at = now()
"""
INSERT_SESSION_SQL = """
INSERT INTO capture_sessions (session_id, started_at, ended_at)
VALUES (%(session_id)s, %(started_at)s, %(ended_at)s)
"""
INSERT_FRAME_SQL = """
INSERT INTO frames (frame_id, session_id, captured_at, status, is_anchor, screening_reason,
                    refs_version, model)
VALUES (%(frame_id)s, %(session_id)s, %(captured_at)s, 'completed'::frame_status, false,
        'changed'::screening_reason, 0, %(model)s)
"""
INSERT_SIGHTING_SQL = """
INSERT INTO sightings (sighting_id, session_id, frame_id, last_frame_id, item, attributes, detail,
                       location, location_norm, room_id, room_tentative, first_seen_at,
                       last_seen_at)
VALUES (%(sighting_id)s, %(session_id)s, %(frame_id)s, %(last_frame_id)s, %(item)s,
        %(attributes)s, %(detail)s, %(location)s, %(location_norm)s, %(room_id)s,
        %(room_tentative)s, %(first_seen_at)s, %(last_seen_at)s)
"""

# Session data, children first (rooms and references are kept).
CLEAR_MESSAGES_SQL = "DELETE FROM messages"
CLEAR_SEARCHES_SQL = "DELETE FROM searches"
CLEAR_CONVERSATIONS_SQL = "DELETE FROM conversations"
CLEAR_SIGHTINGS_SQL = "DELETE FROM sightings"
CLEAR_FRAMES_SQL = "DELETE FROM frames"
CLEAR_SESSIONS_SQL = "DELETE FROM capture_sessions"

SQL_NAMES: dict[str, str] = {
    DELETE_SEED_SIGHTINGS_SQL: "delete_seed_sightings",
    DELETE_SEED_FRAMES_SQL: "delete_seed_frames",
    DELETE_SEED_SESSION_SQL: "delete_seed_session",
    INSERT_ROOM_SQL: "insert_room",
    INSERT_SESSION_SQL: "insert_session",
    INSERT_FRAME_SQL: "insert_frame",
    INSERT_SIGHTING_SQL: "insert_sighting",
    CLEAR_MESSAGES_SQL: "clear_messages",
    CLEAR_SEARCHES_SQL: "clear_searches",
    CLEAR_CONVERSATIONS_SQL: "clear_conversations",
    CLEAR_SIGHTINGS_SQL: "clear_sightings",
    CLEAR_FRAMES_SQL: "clear_frames",
    CLEAR_SESSIONS_SQL: "clear_sessions",
}

_CLEAR_ORDER = (
    CLEAR_MESSAGES_SQL,
    CLEAR_SEARCHES_SQL,
    CLEAR_CONVERSATIONS_SQL,
    CLEAR_SIGHTINGS_SQL,
    CLEAR_FRAMES_SQL,
    CLEAR_SESSIONS_SQL,
)


def _set_schema(conn, schema: str | None) -> None:
    if schema is None:
        return
    from psycopg import sql

    conn.execute(
        sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(check_schema(schema)))
    )


def apply_plan(conn, plan: SeedPlan, schema: str | None = None) -> dict[str, int]:
    """Replace the seed rows with ``plan`` in one transaction. Returns row counts."""
    frame_ids = [f.frame_id for f in plan.frames]
    with conn.transaction():
        _set_schema(conn, schema)
        conn.execute(
            DELETE_SEED_SIGHTINGS_SQL,
            {"sighting_ids": [s.sighting_id for s in plan.sightings], "frame_ids": frame_ids},
        )
        conn.execute(DELETE_SEED_FRAMES_SQL, {"frame_ids": frame_ids})
        conn.execute(DELETE_SEED_SESSION_SQL, {"session_id": plan.session.session_id})
        for r in plan.rooms:
            conn.execute(INSERT_ROOM_SQL, {"room_id": r.room_id, "name": r.name})
        s = plan.session
        conn.execute(
            INSERT_SESSION_SQL,
            {"session_id": s.session_id, "started_at": s.started_at, "ended_at": s.ended_at},
        )
        for f in plan.frames:
            conn.execute(
                INSERT_FRAME_SQL,
                {
                    "frame_id": f.frame_id,
                    "session_id": f.session_id,
                    "captured_at": f.captured_at,
                    "model": SEED_MODEL,
                },
            )
        for g in plan.sightings:
            conn.execute(
                INSERT_SIGHTING_SQL,
                {
                    "sighting_id": g.sighting_id,
                    "session_id": s.session_id,
                    "frame_id": g.frame_id,
                    "last_frame_id": g.last_frame_id,
                    "item": g.item,
                    "attributes": list(g.attributes),
                    "detail": g.detail,
                    "location": g.location,
                    "location_norm": g.location_norm,
                    "room_id": g.room_id,
                    "room_tentative": g.room_tentative,
                    "first_seen_at": g.first_seen_at,
                    "last_seen_at": g.last_seen_at,
                },
            )
    return {
        "rooms": len(plan.rooms),
        "sessions": 1,
        "frames": len(plan.frames),
        "sightings": len(plan.sightings),
    }


def clear_session_data(conn, schema: str | None = None) -> None:
    """Delete messages, searches, conversations, sightings, frames and sessions.
    Rooms and reference embeddings stay."""
    with conn.transaction():
        _set_schema(conn, schema)
        for statement in _CLEAR_ORDER:
            conn.execute(statement)


def _run(schema: str, action) -> int:
    url = database_url()
    # The driver is imported after the DATABASE_URL check, so it runs without the api extra.
    import psycopg

    try:
        with connect(url) as conn:
            result = action(conn)
    except psycopg.Error as exc:
        first_line = (str(exc).strip().splitlines() or [""])[0]
        print(f"error: {type(exc).__name__}: {redact(first_line, url)}", file=sys.stderr)
        return 1
    print(f"schema {schema}: {result}")
    return 0


def run_seed(schema: str, now: datetime | None = None) -> int:
    from datetime import UTC

    check_schema(schema)
    plan = build_plan(now or datetime.now(UTC))
    return _run(schema, lambda conn: f"seeded {apply_plan(conn, plan, schema)}")


def run_clear(schema: str) -> int:
    check_schema(schema)
    return _run(schema, lambda conn: (clear_session_data(conn, schema), "session data cleared")[1])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", required=True, choices=SCHEMAS)
    args = parser.parse_args(argv)
    return run_seed(args.schema)


if __name__ == "__main__":
    sys.exit(main())
