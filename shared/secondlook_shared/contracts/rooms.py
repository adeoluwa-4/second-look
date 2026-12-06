"""Room model (MASTER_SPEC §7.3)."""

from pydantic import UUID4, Field

from ._base import ROOM_NAME_MAX_LENGTH, ContractModel


class Room(ContractModel):
    room_id: UUID4
    name: str = Field(min_length=1, max_length=ROOM_NAME_MAX_LENGTH)
    reference_count: int = Field(default=0, ge=0)
