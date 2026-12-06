"""Database round trips per ``/assistant/query`` (#186).

The deployed backend (Modal us-east) and the Supabase pooler (us-west-2) are about 70 ms
apart, so every round trip on the warm connection costs about that much. A TCP proxy
between the app and Postgres counts round trips: one is a client write that follows a
server reply (pipelined statements go out in one write, so they count once).

Marked ``db``: skipped unless DATABASE_URL is set in the process environment. Resets and
uses the ``test`` schema only.
"""

import socket
import threading
from urllib.parse import urlsplit, urlunsplit

import db_migrate
import pytest
from secondlook_api.store.db import Database
from secondlook_shared.config import load_settings

pytestmark = pytest.mark.db

TOKEN = "fake-demo-token-for-tests"
URL = "/api/v1/assistant/query"


class CountingProxy:
    """Forwards one TCP port to Postgres and counts client-to-server round trips."""

    def __init__(self, host: str, port: int) -> None:
        self._target = (host, port)
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = self._server.getsockname()[1]
        self._lock = threading.Lock()
        self._last = "server"  # who sent last
        self.round_trips = 0
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            upstream = socket.create_connection(self._target)
            for a, b, side in ((client, upstream, "client"), (upstream, client, "server")):
                threading.Thread(target=self._pipe, args=(a, b, side), daemon=True).start()

    def _pipe(self, src: socket.socket, dst: socket.socket, side: str) -> None:
        try:
            while data := src.recv(65536):
                with self._lock:
                    if side == "client" and self._last == "server":
                        self.round_trips += 1
                    self._last = side
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def reset(self) -> None:
        with self._lock:
            self.round_trips = 0
            self._last = "server"

    def close(self) -> None:
        self._server.close()


def _proxied_database() -> tuple[Database, CountingProxy]:
    # The test database is local in CI (no TLS); the proxy only reads byte direction.
    parts = urlsplit(load_settings().database_url.get_secret_value())
    proxy = CountingProxy(parts.hostname or "localhost", parts.port or 5432)
    userinfo = parts.netloc.rpartition("@")[0]
    netloc = f"{userinfo}@127.0.0.1:{proxy.port}" if userinfo else f"127.0.0.1:{proxy.port}"
    url = urlunsplit(parts._replace(netloc=netloc))
    return Database(load_settings(database_url=url), schema="test"), proxy


def _ask(client, text: str, conversation_id: str | None = None) -> dict:
    body = {"text": text, "input_mode": "typed"}
    if conversation_id:
        body["conversation_id"] = conversation_id
    r = client.post(URL, json=body, headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, r.text
    return r.json()


def _round_trips(client, proxy: CountingProxy, text: str, cid: str) -> tuple[int, dict]:
    proxy.reset()
    out = _ask(client, text, cid)
    return proxy.round_trips, out


def test_round_trips_per_question_on_a_warm_connection() -> None:
    from fastapi.testclient import TestClient
    from secondlook_api.app import create_app

    assert db_migrate.run("test", reset=True) == 0
    db, proxy = _proxied_database()
    app = create_app(load_settings(demo_token=TOKEN))
    app.state.query_stores = db.stores
    client = TestClient(app)
    try:
        cid = _ask(client, "Where are my keys?")["conversation_id"]  # opens the connection

        keys, out = _round_trips(client, proxy, "Where are my keys?", cid)
        assert out["outcome"] in ("answered", "no_match")
        # BEGIN, get_pending, SAVEPOINT, [ensure+lock+candidates], [deactivate+insert],
        # RELEASE, SAVEPOINT, [ensure+insert message], RELEASE, COMMIT. Was 14 (#186).
        assert keys <= 10, keys

        reject, out = _round_trips(client, proxy, "Those aren't mine", cid)
        assert out["intent"] == "reject_match"
        # BEGIN, get_pending, SAVEPOINT, [lock+active search], views (when candidates),
        # record_offer (when offered), RELEASE, SAVEPOINT, [ensure+insert], RELEASE, COMMIT.
        assert reject <= 11, reject
    finally:
        db.close()
        proxy.close()


def test_pipelined_unique_violation_rolls_back_to_the_savepoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The pipelined insert reports its error when the pipeline block exits: find_item still
    # retries, rolls back its savepoint only, and the exchange's transaction stays usable.
    from uuid import uuid4

    from secondlook_api.store import search as search_mod
    from secondlook_api.store.search import StorageUnavailable

    assert db_migrate.run("test", reset=True) == 0
    db = Database(load_settings(), schema="test")
    cid = uuid4()
    try:
        with db.stores() as (search, conversations):
            search.find_item(cid, "keys", [])
            conversations.set_pending(cid, "wallet")
            monkeypatch.setattr(search_mod, "DEACTIVATE_SQL", "SELECT 1")  # keep it active
            with pytest.raises(StorageUnavailable):
                search.find_item(cid, "keys", [])  # searches_one_active, every attempt
            monkeypatch.undo()
            assert conversations.get_pending(cid) == "wallet"
            assert search.find_item(cid, "keys", []).kind == "no_match"
        with db.stores() as (search, _):
            (active,) = search.conn.execute(
                "SELECT count(*) FROM searches WHERE conversation_id = %s AND active", (cid,)
            ).fetchone()
        assert active == 1
    finally:
        db.close()
