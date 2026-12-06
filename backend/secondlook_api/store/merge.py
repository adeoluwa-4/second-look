"""Strict merge rule for new sightings (MASTER_SPEC §7.6.4-6, M2-INT-04). Pure: no I/O.

A new sighting merges into an earlier row only if **all** hold (§7.6.5):
same session; same item; same non-null room; same non-null normalized location;
matching visible detail; the earlier row's ``last_seen_at`` within 60 s of the new
frame's ``captured_at`` and, by the glance rule (§7.6.4), within ``GLANCE_GAP`` (12 s); consecutive analyzed frames (the earlier row was last seen in
the session's previous completed frame); the earlier row is not already updated by
another sighting of the same frame; and the two are not from the same frame.
Otherwise a new row is inserted. A merge sets ``last_seen_at`` to the greater time
(§7.6.6, also enforced by a trigger); ``first_seen_at`` never changes. A confirmed
view of the matching room clears the room's tentative flag.

The glance rule (§7.6.4) follows from this: repeats of an item that stays put in
consecutive frames merge into one row, and a move, a room change, a gap of more than
60 s or a skipped frame starts a new row, so history is kept.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from secondlook_shared.contracts import VisionSighting

MERGE_WINDOW = timedelta(seconds=60)  # §7.6.5
# §7.6.4: a glance ends after ~10 s without seeing the item (yosief2007 on #102). A still
# scene is analyzed through its 10 s anchors, so 12 s keeps an item that stays put in one
# row while a gap longer than an anchor interval starts a new glance.
GLANCE_GAP = timedelta(seconds=12)


def location_norm(location: str) -> str:
    """Merge key: lowercased, single-spaced (same as scripts/seed.py)."""
    return " ".join(location.lower().split())


def _detail_key(detail: str | None) -> str | None:
    return " ".join(detail.lower().split()) if detail is not None else None


@dataclass(frozen=True)
class ExistingSighting:
    """The columns of a stored sighting the merge rule reads."""

    sighting_id: UUID
    session_id: UUID
    item: str
    detail: str | None
    room_id: UUID | None
    location_norm: str
    frame_id: UUID
    last_frame_id: UUID
    last_seen_at: datetime


@dataclass(frozen=True)
class Insert:
    sighting: VisionSighting
    location_norm: str


@dataclass(frozen=True)
class Merge:
    sighting_id: UUID
    confirms_room: bool


Write = Insert | Merge


def can_merge(
    new: VisionSighting,
    old: ExistingSighting,
    *,
    frame_id: UUID,
    session_id: UUID,
    captured_at: datetime,
    previous_frame_id: UUID | None,
) -> bool:
    return (
        old.session_id == session_id
        and old.item == new.item
        and new.room_id is not None
        and old.room_id == new.room_id
        and old.location_norm == location_norm(new.location)
        and _detail_key(old.detail) == _detail_key(new.detail)
        and abs(captured_at - old.last_seen_at) <= min(MERGE_WINDOW, GLANCE_GAP)
        and previous_frame_id is not None
        and old.last_frame_id == previous_frame_id
        and frame_id not in (old.frame_id, old.last_frame_id)
    )


def plan_writes(
    sightings: Sequence[VisionSighting],
    existing: Sequence[ExistingSighting],
    *,
    frame_id: UUID,
    session_id: UUID,
    captured_at: datetime,
    previous_frame_id: UUID | None,
) -> list[Write]:
    """One write per new sighting, in order. Each earlier row merges at most once."""
    newest_first = sorted(existing, key=lambda e: (-e.last_seen_at.timestamp(), str(e.sighting_id)))
    used: set[UUID] = set()
    out: list[Write] = []
    for new in sightings:
        match = next(
            (
                old
                for old in newest_first
                if old.sighting_id not in used
                and can_merge(
                    new,
                    old,
                    frame_id=frame_id,
                    session_id=session_id,
                    captured_at=captured_at,
                    previous_frame_id=previous_frame_id,
                )
            ),
            None,
        )
        if match is None:
            out.append(Insert(new, location_norm(new.location)))
        else:
            used.add(match.sighting_id)
            out.append(Merge(match.sighting_id, confirms_room=not new.room_tentative))
    return out
