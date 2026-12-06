"""Two connections racing on one conversation's search (M2-INT-05, Ade on #67).

Marked ``db``: skipped unless DATABASE_URL is set in the process environment. Resets and
uses the ``test`` schema only. The scripted offline version is in tests/api/test_search.py.
"""

import threading
from uuid import uuid4

import db_migrate
import pytest
from secondlook_api.store.search import SearchStore

pytestmark = pytest.mark.db

ROUNDS = 20


def _connect():
    conn = db_migrate.connect(db_migrate.database_url())
    conn.execute("SET search_path TO test")
    return conn


def test_concurrent_find_item_keeps_one_active_search_without_storage_errors() -> None:
    assert db_migrate.run("test", reset=True) == 0
    conversation = uuid4()
    # Two writers that replace the search and reject, plus one that only rejects, so
    # reject_match also races reject_match (Ade on #82).
    items = ("keys", "wallet", None)
    conns = [_connect() for _ in items]
    errors: list[BaseException] = []
    barrier = threading.Barrier(len(items))

    def worker(conn, item: str | None) -> None:
        store = SearchStore(conn)
        for _ in range(ROUNDS):
            barrier.wait()
            try:
                if item is not None:
                    store.find_item(conversation, item, [])
                store.reject_match(conversation)
            except BaseException as exc:  # noqa: BLE001 -- collected and asserted below
                errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=(c, item))
        for c, item in zip(conns, items, strict=True)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    try:
        assert errors == []
        (active,) = (
            conns[0]
            .execute(
                "SELECT count(*) FROM searches WHERE conversation_id = %s AND active",
                (conversation,),
            )
            .fetchone()
        )
        assert active == 1
    finally:
        for c in conns:
            c.close()
