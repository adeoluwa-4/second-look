"""Conversation state for ``/assistant/query`` (M2-INT-06, MASTER_SPEC §7.7).

The clarification **pending item** lives here (``conversations.pending_item``): the
``suggested_item`` awaiting "yes"/"no", never searched until "yes". The active search
lives in ``searches`` (store/search.py).

Each exchange is also recorded as one ``messages`` row (MASTER_SPEC §5.5): the question
text and the answer, input mode, parsed result, outcome and latency, keyed by the
request ID. The schema keeps question and answer in the same row (db/migrations
0001_init.sql), and it stores text only, never audio or image bytes.

The row is **best-effort** (Ade on #114): ``/assistant/query`` writes it in the request's
transaction (store/db.py) but inside its own savepoint, so a failed insert rolls back
only the row, is logged, and never turns a good answer into ``storage_unavailable``.
NUL characters (valid JSON, rejected by Postgres text) are stripped first.

The row is diagnostics, not a record of what the phone showed: a retry with the same
``X-Request-ID`` keeps the first row (``ON CONFLICT DO NOTHING``), even when the retry
was answered differently (for example a repeated "Those aren't mine", or other text).

``ConversationStore`` is the interface; ``PgConversationStore`` uses the database
(schema-neutral, parameterized SQL, autocommit connection); ``MemoryConversationStore``
is for tests and local runs without a database.
"""

import threading
from dataclasses import dataclass, field
from typing import Literal, Protocol
from uuid import UUID

import psycopg

from .search import Connection, StorageUnavailable


@dataclass(frozen=True)
class MessageRecord:
    """One ``messages`` row: a question and its answer. Text only."""

    request_id: UUID
    conversation_id: UUID
    input_mode: Literal["native_text", "typed", "audio"]
    transcript: str
    answer: str
    outcome: str
    intent: str
    search_id: UUID | None = None
    item: str | None = None
    attributes: list[str] = field(default_factory=list)
    reply: str | None = None
    suggested_item: str | None = None
    parser: str | None = None
    source_sighting_ids: list[UUID] = field(default_factory=list)
    has_more_matches: bool = False
    still_processing: bool = False
    stt_ms: int | None = None  # server audio is deferred (ADR-0004)
    total_ms: int | None = None


class ConversationStore(Protocol):
    def get_pending(self, conversation_id: UUID) -> str | None: ...
    def set_pending(self, conversation_id: UUID, item: str | None) -> None: ...
    def record_message(self, message: MessageRecord) -> None: ...


UPSERT_PENDING_SQL = """
INSERT INTO conversations (conversation_id, pending_item)
VALUES (%(conversation_id)s, %(item)s)
ON CONFLICT (conversation_id)
DO UPDATE SET pending_item = EXCLUDED.pending_item, updated_at = now()
"""

GET_PENDING_SQL = """
SELECT pending_item FROM conversations WHERE conversation_id = %(conversation_id)s
"""

# The conversation row may not exist yet ("Who is this?" as the first question).
ENSURE_CONVERSATION_SQL = """
INSERT INTO conversations (conversation_id) VALUES (%(conversation_id)s)
ON CONFLICT (conversation_id) DO NOTHING
"""

# A repeated X-Request-ID (a phone retry after a lost response) keeps the first row.
INSERT_MESSAGE_SQL = """
INSERT INTO messages (
    request_id, conversation_id, search_id, input_mode, transcript, answer, outcome,
    intent, item, attributes, reply, suggested_item, parser, source_sighting_ids,
    has_more_matches, still_processing, stt_ms, total_ms
) VALUES (
    %(request_id)s, %(conversation_id)s, %(search_id)s, %(input_mode)s, %(transcript)s,
    %(answer)s, %(outcome)s, %(intent)s, %(item)s, %(attributes)s, %(reply)s,
    %(suggested_item)s, %(parser)s, %(source_sighting_ids)s, %(has_more_matches)s,
    %(still_processing)s, %(stt_ms)s, %(total_ms)s
)
ON CONFLICT (request_id) DO NOTHING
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

    def record_message(self, message: MessageRecord) -> None:
        """Insert the row in its own savepoint: a failure rolls back the row only."""
        params = {
            k: v.replace("\x00", "") if isinstance(v, str) else v for k, v in vars(message).items()
        }
        try:
            # Pipelined: one round trip for both inserts (#186).
            with self.conn.transaction(), self.conn.pipeline():
                self.conn.execute(
                    ENSURE_CONVERSATION_SQL, {"conversation_id": message.conversation_id}
                )
                self.conn.execute(INSERT_MESSAGE_SQL, params)
        except (OSError, psycopg.Error) as exc:
            raise StorageUnavailable(type(exc).__name__) from exc


class MemoryConversationStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[UUID, str | None] = {}
        self.messages: list[MessageRecord] = []

    def get_pending(self, conversation_id: UUID) -> str | None:
        with self._lock:
            return self._pending.get(conversation_id)

    def set_pending(self, conversation_id: UUID, item: str | None) -> None:
        with self._lock:
            self._pending[conversation_id] = item.strip().lower() if item else None

    def record_message(self, message: MessageRecord) -> None:
        with self._lock:
            if all(m.request_id != message.request_id for m in self.messages):
                self.messages.append(message)
