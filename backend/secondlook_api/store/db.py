"""Database access for request handlers (one psycopg connection, serialized).

``Database.stores()`` yields the search and conversation stores on one autocommit
connection. The connection opens lazily on first use and is reopened after it breaks.
A missing ``DATABASE_URL`` or an unreachable database raises ``StorageUnavailable``,
which ``/assistant/query`` answers as ``storage_unavailable`` (§11).

One connection behind a lock is enough for one household and one phone (§6.3); a pool
can replace it without changing callers. ``prepare_threshold=None`` keeps it working
behind a transaction pooler (Supabase port 6543).
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from secondlook_shared.config import Settings

from .conversations import PgConversationStore
from .search import SearchStore, StorageUnavailable

CONNECT_TIMEOUT_S = 5


class Database:
    def __init__(self, settings: Settings) -> None:
        self._url = settings.database_url
        self._lock = threading.Lock()
        self._conn: psycopg.Connection | None = None

    def _connection(self) -> psycopg.Connection:
        if self._url is None:
            raise StorageUnavailable("DATABASE_URL is not set")
        if self._conn is None or self._conn.closed or self._conn.broken:
            try:
                self._conn = psycopg.connect(
                    self._url.get_secret_value(),
                    autocommit=True,
                    prepare_threshold=None,
                    connect_timeout=CONNECT_TIMEOUT_S,
                )
            except (OSError, psycopg.Error) as exc:
                raise StorageUnavailable(type(exc).__name__) from None
        return self._conn

    @contextmanager
    def stores(self) -> Iterator[tuple[SearchStore, PgConversationStore]]:
        with self._lock:
            conn = self._connection()
            yield SearchStore(conn), PgConversationStore(conn)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
