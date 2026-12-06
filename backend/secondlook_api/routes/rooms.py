"""Rooms and reference photos (M2-INT-01, MASTER_SPEC §5.3 A, §7.2 routes 2-7).

- ``POST /rooms``, ``GET /rooms``, ``PATCH /rooms/{id}`` (rename keeps the ID),
  ``DELETE /rooms/{id}`` (204; sightings in that room keep ``room_id = null``).
- ``POST /rooms/{id}/reference-frames``: multipart, one ``images`` part per photo
  (1-20, §7.1), each a JPEG of at most 300 KB. The photos are embedded by the vision
  provider (``embed_images``, 384 floats each), only the vectors are kept, and the
  global ``refs_version`` is bumped. The image bytes are dropped (§10).
- ``DELETE /rooms/{id}/reference-frames``: removes the room's vectors, bumps
  ``refs_version``.

``RoomStore`` is the storage interface. ``MemoryRoomStore`` keeps everything in
process memory; the Postgres store (``rooms``, ``room_references``,
``reference_state`` in db/migrations/0001_init.sql, where ``ON DELETE SET NULL``
nulls sightings) replaces it without changing the routes.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Protocol
from uuid import UUID, uuid4

from fastapi import File, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator
from secondlook_shared.contracts import ROOM_NAME_MAX_LENGTH, Room

from ..auth import protected_router
from ..errors import ApiError

router = protected_router(tags=["rooms"])

MAX_REFERENCE_BATCH = 20  # §7.1
MAX_REFERENCE_BYTES = 300 * 1024  # same limit as frames (§7.1)
EMBEDDING_SIZE = 384  # §7.4 DINOv2 ViT-S/14
JPEG_MAGIC = b"\xff\xd8\xff"


@dataclass
class RoomRecord:
    room_id: UUID
    name: str
    references: list[list[float]] = field(default_factory=list)

    def to_contract(self) -> Room:
        return Room(room_id=self.room_id, name=self.name, reference_count=len(self.references))


class RoomStore(Protocol):
    def list_rooms(self) -> list[RoomRecord]: ...
    def get_room(self, room_id: UUID) -> RoomRecord | None: ...
    def create_room(self, name: str) -> RoomRecord: ...
    def rename_room(self, room_id: UUID, name: str) -> RoomRecord | None: ...
    def delete_room(self, room_id: UUID) -> bool: ...
    def add_references(
        self, room_id: UUID, vectors: list[list[float]]
    ) -> tuple[RoomRecord, int] | None: ...
    def clear_references(self, room_id: UUID) -> tuple[RoomRecord, int] | None: ...
    def room_ids(self) -> list[UUID]: ...
    @property
    def refs_version(self) -> int: ...


class MemoryRoomStore:
    """Thread-safe in-memory rooms. ``sighting_rooms`` stands in for the
    ``sightings.room_id`` column so the delete rule (room → null) is testable."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rooms: dict[UUID, RoomRecord] = {}
        self._order: list[UUID] = []
        self._refs_version = 0
        self.sighting_rooms: dict[UUID, UUID | None] = {}

    @property
    def refs_version(self) -> int:
        return self._refs_version

    def list_rooms(self) -> list[RoomRecord]:
        with self._lock:
            return [self._rooms[i] for i in self._order]

    def get_room(self, room_id: UUID) -> RoomRecord | None:
        with self._lock:
            return self._rooms.get(room_id)

    def room_ids(self) -> list[UUID]:
        with self._lock:
            return list(self._order)

    def create_room(self, name: str) -> RoomRecord:
        record = RoomRecord(room_id=uuid4(), name=name)
        with self._lock:
            self._rooms[record.room_id] = record
            self._order.append(record.room_id)
        return record

    def rename_room(self, room_id: UUID, name: str) -> RoomRecord | None:
        with self._lock:
            record = self._rooms.get(room_id)
            if record is not None:
                record.name = name
            return record

    def delete_room(self, room_id: UUID) -> bool:
        with self._lock:
            record = self._rooms.pop(room_id, None)
            if record is None:
                return False
            self._order.remove(room_id)
            if record.references:
                self._refs_version += 1  # matcher must drop this room's vectors
            for sid, rid in self.sighting_rooms.items():
                if rid == room_id:
                    self.sighting_rooms[sid] = None
            return True

    def add_references(
        self, room_id: UUID, vectors: list[list[float]]
    ) -> tuple[RoomRecord, int] | None:
        with self._lock:
            record = self._rooms.get(room_id)
            if record is None:
                return None
            record.references.extend(vectors)
            self._refs_version += 1
            return record, self._refs_version

    def clear_references(self, room_id: UUID) -> tuple[RoomRecord, int] | None:
        with self._lock:
            record = self._rooms.get(room_id)
            if record is None:
                return None
            record.references.clear()
            self._refs_version += 1
            return record, self._refs_version


# --- Bodies --------------------------------------------------------------------


class RoomName(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(min_length=1, max_length=ROOM_NAME_MAX_LENGTH)

    @field_validator("name", mode="before")
    @classmethod
    def _trim(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ReferenceFramesAdded(BaseModel):
    room_id: UUID
    added: int
    reference_count: int
    refs_version: int


class ReferenceFramesCleared(BaseModel):
    room_id: UUID
    reference_count: int
    refs_version: int


def rooms_of(request: Request) -> RoomStore:
    return request.app.state.room_store


Embed = Callable[[list[bytes]], list[list[float]]]


def _not_found() -> ApiError:
    return ApiError("NOT_FOUND", "unknown room")


@router.post("/rooms", response_model=Room)
def create_room(body: RoomName, request: Request) -> Room:
    return rooms_of(request).create_room(body.name).to_contract()


@router.get("/rooms", response_model=list[Room])
def list_rooms(request: Request) -> list[Room]:
    return [r.to_contract() for r in rooms_of(request).list_rooms()]


@router.patch("/rooms/{room_id}", response_model=Room)
def rename_room(room_id: UUID, body: RoomName, request: Request) -> Room:
    record = rooms_of(request).rename_room(room_id, body.name)
    if record is None:
        raise _not_found()
    return record.to_contract()


@router.delete("/rooms/{room_id}", status_code=204)
def delete_room(room_id: UUID, request: Request) -> Response:
    if not rooms_of(request).delete_room(room_id):
        raise _not_found()
    return Response(status_code=204)


@router.post("/rooms/{room_id}/reference-frames", response_model=ReferenceFramesAdded)
async def add_reference_frames(
    room_id: UUID,
    request: Request,
    images: Annotated[list[UploadFile], File()],
) -> ReferenceFramesAdded:
    store = rooms_of(request)
    if store.get_room(room_id) is None:
        raise _not_found()
    if not 1 <= len(images) <= MAX_REFERENCE_BATCH:
        raise ApiError("INVALID_INPUT", f"images: send 1-{MAX_REFERENCE_BATCH} photos")
    photos: list[bytes] = []
    for i, upload in enumerate(images):
        data = await upload.read(MAX_REFERENCE_BYTES + 1)
        if len(data) > MAX_REFERENCE_BYTES:
            raise ApiError("PAYLOAD_TOO_LARGE", f"images[{i}]: larger than 300 KB")
        if not data.startswith(JPEG_MAGIC):
            raise ApiError("INVALID_MEDIA", f"images[{i}]: must be a JPEG")
        photos.append(data)

    embed: Embed = request.app.state.vision.embed_images
    try:
        vectors = await run_in_threadpool(embed, photos)
    except NotImplementedError:
        raise ApiError("MODEL_UNAVAILABLE", "room matching is not available yet") from None
    except Exception:  # noqa: BLE001 - worker failure: no partial batch is stored
        raise ApiError("MODEL_UNAVAILABLE", "could not process the photos") from None
    finally:
        photos.clear()  # bytes released (§10)
    if len(vectors) != len(images) or any(len(v) != EMBEDDING_SIZE for v in vectors):
        raise ApiError("MODEL_UNAVAILABLE", "room matcher returned an unexpected result")

    result = store.add_references(room_id, vectors)
    if result is None:  # deleted while embedding
        raise _not_found()
    record, version = result
    return ReferenceFramesAdded(
        room_id=room_id,
        added=len(vectors),
        reference_count=len(record.references),
        refs_version=version,
    )


@router.delete("/rooms/{room_id}/reference-frames", response_model=ReferenceFramesCleared)
def clear_reference_frames(room_id: UUID, request: Request) -> ReferenceFramesCleared:
    result = rooms_of(request).clear_references(room_id)
    if result is None:
        raise _not_found()
    _, version = result
    return ReferenceFramesCleared(room_id=room_id, reference_count=0, refs_version=version)
