"""Conversation state for ``/assistant/query`` (M2-INT-06, MASTER_SPEC §7.7).

Only the clarification **pending item** lives here (``conversations.pending_item``):
the ``suggested_item`` awaiting "yes"/"no", never searched until "yes". The active
search lives in ``searches`` (store/search.py).

``ConversationStore`` is the interface; ``PgConversationStore`` uses the database
(schema-neutral, parameterized SQL, autocommit connection); ``MemoryConversationStore``
is for tests and local runs without a database.
"""

import threading
from typing import Protocol
from uuid import UUID

import psycopg

from .search import Connection, StorageUnavailable


class ConversationStore(Protocol):
    def get_pending(self, conversation_id: UUID) -> str | None: ...
    def set_pending(self, conversation_id: UUID, item: str | None) -> None: ...


UPSERT_PENDING_SQL = """
INSERT INTO conversations (conversation_id, pending_item)
VALUES (%(conversation_id)s, %(item)s)
ON CONFLICT (conversation_id)
DO UPDATE SET pending_item = EXCLUDED.pending_item, updated_at = now()
"""

GET_PENDING_SQL = """
SELECT pending_item FROM conversations WHERE conversation_id = %(conversation_id)s
"""


class PgConversationStore:
    def __init__(self, conn: Connection) -> None:
        self.conn = conn

    def get_pending(self, conversation_id: UUID) -> str | None:
        try:
            row = self.conn.execute(
                GET_PENDING_SQL, {"conversation_id": conversation_id}
            ).fetchone()
        except (OSError, psycopg.Error) as exc:
            raise StorageUnavailable(type(exc).__name__) from exc
        return row[0] if row else None

    def set_pending(self, conversation_id: UUID, item: str | None) -> None:
        value = item.strip().lower() if item else None
        try:
            self.conn.execute(
                UPSERT_PENDING_SQL, {"conversation_id": conversation_id, "item": value}
            )
        except (OSError, psycopg.Error) as exc:
            raise StorageUnavailable(type(exc).__name__) from exc


class MemoryConversationStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[UUID, str | None] = {}

    def get_pending(self, conversation_id: UUID) -> str | None:
        with self._lock:
            return self._pending.get(conversation_id)

    def set_pending(self, conversation_id: UUID, item: str | None) -> None:
        with self._lock:
            self._pending[conversation_id] = item.strip().lower() if item else None
