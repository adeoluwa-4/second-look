"""One Postgres connection for the backend, serialized (one household, one phone, §6.3).

Opened lazily, reopened after it breaks; autocommit, with ``prepare_threshold=None``
so it works behind a transaction pooler (Supabase port 6543). Any driver or network
error inside :meth:`Pg.connection` becomes ``StorageUnavailable``, which routes answer
as 503 ``STORAGE_UNAVAILABLE`` (§7.1) and ``/assistant/query`` as outcome
``storage_unavailable`` (§11).
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import psycopg.sql
from pydantic import SecretStr

CONNECT_TIMEOUT_S = 5


class StorageUnavailable(Exception):
    """The database could not be reached or failed."""


class Pg:
    def __init__(self, url: SecretStr, schema: str | None = None) -> None:
        self._url = url
        self._schema = schema  # tests use "test"; None keeps the server default (public)
        self._lock = threading.RLock()
        self._conn: psycopg.Connection | None = None

    def _open(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed or self._conn.broken:
            self._conn = psycopg.connect(
                self._url.get_secret_value(),
                autocommit=True,
                prepare_threshold=None,
                connect_timeout=CONNECT_TIMEOUT_S,
            )
            if self._schema is not None:
                self._conn.execute(
                    psycopg.sql.SQL("SET search_path TO {}").format(
                        psycopg.sql.Identifier(self._schema)
                    )
                )
        return self._conn

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        with self._lock:
            try:
                yield self._open()
            except (OSError, psycopg.Error) as exc:
                raise StorageUnavailable(type(exc).__name__) from None

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
