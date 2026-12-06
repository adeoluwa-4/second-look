"""Database access for request handlers (one psycopg connection, serialized).

``Database.stores()`` yields the search and conversation stores on one autocommit
connection. The connection opens lazily on first use and is reopened after it breaks.
A missing ``DATABASE_URL`` or an unreachable database raises ``StorageUnavailable``,
which ``/assistant/query`` answers as ``storage_unavailable`` (§11).

One connection behind a lock is enough for one household and one phone (§6.3); a pool
can replace it without changing callers. ``prepare_threshold=None`` keeps it working
behind a transaction pooler (Supabase port 6543).

Each ``stores()`` block is **one transaction**: the search, the pending item and the
``messages`` row of one exchange commit together or not at all (the stores' own
transactions become savepoints inside it). A failure rolls everything back, so a retry
starts from the same state.

Bounded under the phone's 15 s timeout (Ade on #95): a request waits at most
``LOCK_WAIT_S`` for the connection, and a watchdog cancels its queries after
``QUERY_BUDGET_S`` (a client-side cancel request, which also works through the pooler,
where a session ``statement_timeout`` cannot be relied on). Either way the request
answers ``storage_unavailable`` and the next one can run.
"""

import contextlib
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import psycopg.sql
from secondlook_shared.config import Settings

from .conversations import PgConversationStore
from .search import SearchStore, StorageUnavailable

CONNECT_TIMEOUT_S = 5
LOCK_WAIT_S = 5.0
QUERY_BUDGET_S = 8.0


class Database:
    def __init__(self, settings: Settings, schema: str | None = None) -> None:
        self._url = settings.database_url
        self._schema = schema  # tests use "test"; None keeps the server default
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
            if self._schema is not None:
                self._conn.execute(
                    psycopg.sql.SQL("SET search_path TO {}").format(
                        psycopg.sql.Identifier(self._schema)
                    )
                )
        return self._conn

    @staticmethod
    def _cancel(conn: psycopg.Connection) -> None:
        with contextlib.suppress(Exception):
            conn.cancel_safe(timeout=2)

    @contextmanager
    def stores(self) -> Iterator[tuple[SearchStore, PgConversationStore]]:
        if not self._lock.acquire(timeout=LOCK_WAIT_S):
            raise StorageUnavailable("database busy")
        try:
            conn = self._connection()
            watchdog = threading.Timer(QUERY_BUDGET_S, self._cancel, args=(conn,))
            watchdog.daemon = True
            watchdog.start()
            try:
                with conn.transaction():
                    yield SearchStore(conn), PgConversationStore(conn)
            except (OSError, psycopg.Error) as exc:  # BEGIN, COMMIT or ROLLBACK failed
                raise StorageUnavailable(type(exc).__name__) from exc
            finally:
                watchdog.cancel()
        finally:
            self._lock.release()

    def ping(self, timeout_s: float) -> None:
        """``SELECT 1`` on the query connection for ``GET /health`` (#142).

        Waits at most ``timeout_s`` for the connection, and cancels the query after it.
        Raises ``StorageUnavailable`` on any failure (no details: they may hold the URL).
        """
        if not self._lock.acquire(timeout=timeout_s):
            raise StorageUnavailable("database busy")
        try:
            conn = self._connection()
            watchdog = threading.Timer(timeout_s, self._cancel, args=(conn,))
            watchdog.daemon = True
            watchdog.start()
            try:
                conn.execute("SELECT 1").fetchone()
            except (OSError, psycopg.Error) as exc:
                raise StorageUnavailable(type(exc).__name__) from None
            finally:
                watchdog.cancel()
        finally:
            self._lock.release()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
