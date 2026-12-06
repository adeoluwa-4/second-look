"""Pending item, messages rows and connection handling against Postgres (M2-INT-06).

Marked ``db``: skipped unless DATABASE_URL is set in the process environment. Resets and
uses the ``test`` schema only.
"""

from uuid import UUID, uuid4

import db_migrate
import pytest
from secondlook_api.store.db import Database
from secondlook_shared.config import load_settings

pytestmark = pytest.mark.db

TOKEN = "fake-demo-token-for-tests"
URL = "/api/v1/assistant/query"


def test_pending_item_get_set_clear_and_reopen() -> None:
    assert db_migrate.run("test", reset=True) == 0
    db = Database(load_settings(), schema="test")
    a, b = uuid4(), uuid4()
    with db.stores() as (_, conversations):
        assert conversations.get_pending(a) is None  # no row yet
        conversations.set_pending(a, " Keys ")
        conversations.set_pending(b, "wallet")
        assert conversations.get_pending(a) == "keys"
        conversations.set_pending(a, None)
        assert conversations.get_pending(a) is None
        assert conversations.get_pending(b) == "wallet"
    db.close()  # the next request reopens the connection lazily
    with db.stores() as (_, conversations):
        assert conversations.get_pending(b) == "wallet"
    db.close()


def _app_on_test_schema(db: Database):
    from fastapi.testclient import TestClient
    from secondlook_api.app import create_app

    app = create_app(load_settings(demo_token=TOKEN))
    app.state.query_stores = db.stores
    return TestClient(app)


def _ask(client, text: str, conversation_id: str | None = None) -> dict:
    body = {"text": text, "input_mode": "typed"}
    if conversation_id:
        body["conversation_id"] = conversation_id
    r = client.post(URL, json=body, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, r.text
    return r.json()


def test_each_exchange_writes_one_message_row() -> None:
    # MASTER_SPEC §5.5: question, answer, input mode, parsed result and latency; text only.
    assert db_migrate.run("test", reset=True) == 0
    db = Database(load_settings(), schema="test")
    client = _app_on_test_schema(db)
    first = _ask(client, "Who is this?")  # no conversation row yet
    cid = first["conversation_id"]
    second = _ask(client, "the thing I open the door with", cid)
    third = _ask(client, "Where are my keys?", cid)
    with db.stores() as (search, _):
        rows = search.conn.execute(
            "SELECT request_id, transcript, answer, outcome, intent, suggested_item,"
            " parser, search_id IS NOT NULL, total_ms FROM messages"
            " WHERE conversation_id = %s ORDER BY created_at",
            (UUID(cid),),
        ).fetchall()
    assert [r[0] for r in rows] == [UUID(x["request_id"]) for x in (first, second, third)]
    assert [(r[1], r[2], r[3]) for r in rows] == [
        (x["transcript"], x["answer"], x["outcome"]) for x in (first, second, third)
    ]
    assert rows[1][5] == "keys" and rows[2][7] is True  # suggestion; search linked
    assert all(r[6] == "rules" and r[8] >= 0 for r in rows)
    db.close()


def test_failed_message_write_rolls_back_the_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    # Same transaction: if the message row fails, the pending item is not stored either.
    from secondlook_api.store import conversations as conv_mod

    assert db_migrate.run("test", reset=True) == 0
    db = Database(load_settings(), schema="test")
    client = _app_on_test_schema(db)
    cid = _ask(client, "Who is this?")["conversation_id"]

    def broken(self, message):
        raise conv_mod.StorageUnavailable("OperationalError")

    monkeypatch.setattr(conv_mod.PgConversationStore, "record_message", broken)
    out = _ask(client, "the thing I open the door with", cid)
    assert out["outcome"] == "storage_unavailable"
    monkeypatch.undo()
    with db.stores() as (search, conversations):
        assert conversations.get_pending(UUID(cid)) is None
        (count,) = search.conn.execute("SELECT count(*) FROM messages").fetchone()
    assert count == 1
    db.close()
