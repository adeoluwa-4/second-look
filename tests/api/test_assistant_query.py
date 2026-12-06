"""/assistant/query orchestration (M2-INT-06, MASTER_SPEC §7.7, §11). Mocks only.

The search store here is in memory but uses search.py's own ranking and
continuation (``rank``, ``next_offer``), so the order and the "identical answer" skip
are the real ones; SQL is covered by tests/api/test_search.py.
"""

import contextlib
import io
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pglast
import psycopg
import pytest
from fastapi.testclient import TestClient
from secondlook_api.app import API_PREFIX, create_app
from secondlook_api.assistant import KNOWN_ITEMS, decide
from secondlook_api.logs import LOGGER_NAME, JsonFormatter
from secondlook_api.queue import QueuedFrame
from secondlook_api.store import conversations as conv_mod
from secondlook_api.store.conversations import (
    INSERT_MESSAGE_SQL,
    MemoryConversationStore,
    MessageRecord,
    PgConversationStore,
)
from secondlook_api.store.db import Database
from secondlook_api.store.search import (
    Candidate,
    SearchResult,
    StorageUnavailable,
    item_forms,
    next_offer,
    rank,
)
from secondlook_shared.config import load_settings
from secondlook_shared.contracts import AssistantResponse, ParsedQuestion, SightingView
from secondlook_text import compose as text_compose
from secondlook_text import parse as text_parse

TOKEN = "fake-demo-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
URL = f"{API_PREFIX}/assistant/query"
NOW = datetime.now(UTC)


def sighting(item, detail, room, location, minutes_ago, attributes=()) -> Candidate:
    seen = NOW - timedelta(minutes=minutes_ago)
    return Candidate(
        SightingView(
            sighting_id=uuid4(),
            item=item,
            detail=detail,
            room_name=room,
            room_tentative=False,
            location=location,
            first_seen_at=seen - timedelta(minutes=1),
            seen_at=seen,
        ),
        tuple(attributes),
    )


# Demo household (§13): two look-alike remotes that differ by colour, plus a repeat of
# the black one that would be spoken identically (skipped by continuation).
BLACK_REMOTE = sighting("remote", "black", "Living room", "on the couch", 5)
SILVER_REMOTE = sighting("remote", "silver", "Living room", "on the TV stand", 20)
BLACK_AGAIN = sighting("remote", "black", "Living room", "on the couch", 60)
KEYS = sighting("keys", None, "Kitchen", "on the counter", 10)
WALLET = sighting("wallet", "brown", "Bedroom", "on the dresser", 30)
RED_GLASSES = sighting("glasses", "red", "Bedroom", "on the nightstand", 90, ["red"])
BLUE_GLASSES = sighting("glasses", "blue", "Kitchen", "on the table", 2, ["blue"])
SEED = [BLACK_REMOTE, SILVER_REMOTE, BLACK_AGAIN, KEYS, WALLET, RED_GLASSES, BLUE_GLASSES]


class MemorySearchStore:
    """SearchStore semantics (§7.7) over a list, using search.py's rank and next_offer."""

    def __init__(self, candidates: list[Candidate]) -> None:
        self.candidates = candidates
        self.active: dict[UUID, dict] = {}
        self.calls: list[tuple] = []

    def find_item(self, conversation_id, item, attributes):
        self.calls.append(("find_item", item, list(attributes)))
        forms = set(item_forms(item.strip().lower()))
        ranked = rank([c for c in self.candidates if c.view.item in forms], attributes)
        views = {c.view.sighting_id: c.view for c in ranked}
        order = [c.view.sighting_id for c in ranked]
        offer = next_offer(order, [], views)
        self.active[conversation_id] = {
            "item": item,
            "order": order,
            "offered": [offer.sighting_id] if offer.sighting_id else [],
            "views": views,
        }
        if offer.sighting_id is None:
            return SearchResult("no_match", item=item)
        return SearchResult("answered", views[offer.sighting_id], offer.has_more, None, item)

    def reject_match(self, conversation_id):
        self.calls.append(("reject_match",))
        s = self.active.get(conversation_id)
        if s is None:
            return SearchResult("needs_item")
        offer = next_offer(s["order"], s["offered"], s["views"])
        if offer.sighting_id is None:
            return SearchResult("exhausted", item=s["item"])
        s["offered"].append(offer.sighting_id)
        return SearchResult(
            "answered", s["views"][offer.sighting_id], offer.has_more, None, s["item"]
        )


class Harness:
    def __init__(self, **settings) -> None:
        self.app = create_app(load_settings(demo_token=TOKEN, **settings))
        self.search = MemorySearchStore(SEED)
        self.conversations = MemoryConversationStore()
        self.app.state.query_stores = lambda: contextlib.nullcontext(
            (self.search, self.conversations)
        )
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.conversation_id: str | None = None

    def ask(self, text: str, **extra) -> dict:
        body = {"text": text, "input_mode": "typed", **extra}
        if self.conversation_id:
            body.setdefault("conversation_id", self.conversation_id)
        r = self.client.post(URL, json=body, headers=AUTH)
        assert r.status_code == 200, r.text
        out = r.json()
        AssistantResponse.model_validate(out)
        self.conversation_id = out["conversation_id"]
        return out

    @property
    def pending(self) -> str | None:
        return self.conversations.get_pending(UUID(self.conversation_id))


@pytest.fixture
def h() -> Harness:
    return Harness()


# ---------------------------------------------------------------- find and continue


def test_find_answers_with_source_and_new_conversation(h: Harness) -> None:
    out = h.ask("Where's the remote?")
    assert out["outcome"] == "answered" and out["intent"] == "find_item"
    assert out["item"] == "remote" and out["transcript"] == "Where's the remote?"
    assert "black remote" in out["answer"] and "couch" in out["answer"]
    assert out["sources"] == [
        {
            "type": "sighting",
            "id": str(BLACK_REMOTE.view.sighting_id),
            "seen_at": BLACK_REMOTE.view.seen_at.isoformat().replace("+00:00", "Z"),
        }
    ]
    assert out["has_more_matches"] is True and out["still_processing"] is False
    UUID(out["conversation_id"], version=4)


def test_those_arent_mine_three_times_with_look_alike_remotes(h: Harness) -> None:
    """Demo check 4 (#50): remote, then the other remote, then no further match."""
    first = h.ask("Where's the remote?")
    second = h.ask("Those aren't mine")
    third = h.ask("Those aren't mine")
    assert "black remote" in first["answer"]
    assert second["outcome"] == "answered" and second["intent"] == "reject_match"
    assert "silver remote" in second["answer"] and "TV stand" in second["answer"]
    assert second["has_more_matches"] is False  # the second black one sounds the same
    assert second["sources"][0]["id"] == str(SILVER_REMOTE.view.sighting_id)
    assert third["outcome"] == "no_match"
    assert third["answer"] == "I don't have another match."
    assert third["sources"] == [] and third["item"] == "remote"


def test_reject_with_no_active_search_asks_which_item(h: Harness) -> None:
    out = h.ask("Those aren't mine")
    assert out["outcome"] == "needs_clarification"
    assert out["answer"] == "Which item are you looking for?"


def test_new_item_replaces_the_active_search(h: Harness) -> None:
    h.ask("Where's the remote?")
    assert "wallet" in h.ask("Where is my wallet?")["answer"]
    # Rejecting now continues the wallet search, not the remote one.
    assert h.ask("Those aren't mine")["answer"] == "I don't have another match."


def test_attributes_rank_first(h: Harness) -> None:
    out = h.ask("Where are my red glasses?")
    assert out["attributes"] == ["red"]
    assert out["sources"][0]["id"] == str(RED_GLASSES.view.sighting_id)


def test_never_seen_item_is_no_match(h: Harness) -> None:
    out = h.ask("Where is my phone?")
    assert out["outcome"] == "no_match" and out["answer"] == "I haven't seen the phone yet."


def test_who_is_this_is_unsupported(h: Harness) -> None:
    out = h.ask("Who is this?")
    assert out["outcome"] == "unsupported" and out["intent"] == "identify_person"
    assert h.search.calls == []


def test_vague_question_asks_which_item(h: Harness) -> None:
    out = h.ask("I can't find it.")
    assert out["outcome"] == "needs_clarification" and out["answer"] == (
        "Which item are you looking for?"
    )


# ---------------------------------------------------------------- clarification (§7.7)


def suggest_keys(h: Harness) -> None:
    out = h.ask("the thing I open the door with")
    assert out["outcome"] == "needs_clarification"
    assert out["answer"] == "Do you mean the keys?" and out["item"] == "keys"
    assert h.pending == "keys" and h.search.calls == []  # never searched before "yes"


def test_clarify_then_named_item_beats_reply_no(h: Harness) -> None:
    suggest_keys(h)
    out = h.ask("No, the wallet")
    assert out["outcome"] == "answered" and out["item"] == "wallet"
    assert "wallet" in out["answer"] and h.pending is None
    assert h.search.calls == [("find_item", "wallet", [])]


def test_clarify_then_no_asks_and_a_later_yes_never_searches_keys(h: Harness) -> None:
    suggest_keys(h)
    out = h.ask("no")
    assert out["outcome"] == "needs_clarification"
    assert out["answer"] == "Which item are you looking for?" and h.pending is None
    again = h.ask("yes")
    assert again["answer"] == "Which item are you looking for?"
    assert h.search.calls == []


def test_clarify_then_yes_searches_the_pending_item(h: Harness) -> None:
    suggest_keys(h)
    out = h.ask("yes")
    assert out["outcome"] == "answered" and out["item"] == "keys"
    assert "keys" in out["answer"] and "counter" in out["answer"]
    assert h.pending is None and h.search.calls == [("find_item", "keys", [])]


def test_retry_of_yes_after_storage_failure_still_searches_the_pending_item(h: Harness) -> None:
    """yosief2007 on #95: a failed lookup must keep the confirmation context."""
    suggest_keys(h)
    real = h.search.find_item
    failures = [StorageUnavailable("OperationalError")]

    def flaky(*args):
        if failures:
            raise failures.pop()
        return real(*args)

    h.search.find_item = flaky
    first = h.ask("yes")
    assert first["outcome"] == "storage_unavailable" and h.pending == "keys"
    retry = h.ask("yes")
    assert retry["outcome"] == "answered" and retry["item"] == "keys"
    assert h.pending is None


def test_named_item_failure_keeps_the_pending_item_until_a_search_succeeds(h: Harness) -> None:
    suggest_keys(h)
    h.search.find_item = lambda *a: (_ for _ in ()).throw(StorageUnavailable("x"))
    assert h.ask("No, the wallet")["outcome"] == "storage_unavailable"
    assert h.pending == "keys"


def test_failed_clear_on_rejection_never_skips_a_match(h: Harness) -> None:
    """yosief2007 (r4815661564) and Ade on #95: active remote search, pending keys,
    a one-time failure clearing the suggestion, the same rejection sent twice."""
    assert "black remote" in h.ask("Where's the remote?")["answer"]
    assert h.ask("the thing I open the door with")["answer"] == "Do you mean the keys?"
    assert h.pending == "keys"
    real = h.conversations.set_pending
    failures = [StorageUnavailable("OperationalError")]

    def flaky(conversation_id, item):
        if item is None and failures:
            raise failures.pop()
        return real(conversation_id, item)

    h.conversations.set_pending = flaky
    first = h.ask("Those aren't mine")
    assert first["outcome"] == "storage_unavailable"
    retry = h.ask("Those aren't mine")
    assert retry["outcome"] == "answered" and "silver remote" in retry["answer"]
    assert h.pending is None
    assert h.ask("Those aren't mine")["answer"] == "I don't have another match."


def test_new_item_request_clears_the_pending_item(h: Harness) -> None:
    suggest_keys(h)
    h.ask("Where's the remote?")
    assert h.pending is None
    assert h.ask("yes")["answer"] == "Which item are you looking for?"


def test_pending_is_per_conversation(h: Harness) -> None:
    suggest_keys(h)
    other = h.ask("yes", conversation_id=str(uuid4()))
    assert other["answer"] == "Which item are you looking for?"
    assert h.conversations.get_pending(UUID(other["conversation_id"])) is None


# ---------------------------------------------------------------- failures and flags


def test_storage_unavailable_answers_politely() -> None:
    h = Harness()

    @contextlib.contextmanager
    def down():
        raise StorageUnavailable("OperationalError")
        yield

    h.app.state.query_stores = down
    out = h.ask("Where are my keys?")
    assert out["outcome"] == "storage_unavailable"
    assert out["answer"] == "I couldn't check the last sighting right now."
    assert out["intent"] == "find_item" and out["item"] == "keys"


def test_no_database_configured_is_storage_unavailable() -> None:
    app = create_app(load_settings(demo_token=TOKEN))  # real Database, no DATABASE_URL
    r = TestClient(app).post(
        URL, json={"text": "Where are my keys?", "input_mode": "typed"}, headers=AUTH
    )
    assert r.status_code == 200 and r.json()["outcome"] == "storage_unavailable"


def test_failure_mid_search_is_storage_unavailable(h: Harness) -> None:
    def broken(*args):
        raise StorageUnavailable("OperationalError")

    h.search.find_item = broken
    assert h.ask("Where are my keys?")["outcome"] == "storage_unavailable"


def test_still_processing_comes_from_the_queue(h: Harness) -> None:
    h.app.state.frame_queue.admit(
        QueuedFrame(
            frame_id=uuid4(),
            session_id=uuid4(),
            captured_at=NOW,
            is_anchor=True,
            reason="anchor",
            image=b"\xff\xd8\xff",
        )
    )
    out = h.ask("Where's the remote?")
    assert out["still_processing"] is True
    assert out["answer"].endswith("I'm still processing some recent views.")


@pytest.mark.parametrize("provider", ["mock", "modal"])
def test_parser_timeout_setting_reaches_parse_question(
    monkeypatch: pytest.MonkeyPatch, modal_secrets, provider: str
) -> None:
    monkeypatch.setenv("TEXT_PROVIDER", provider)
    seen: dict = {}
    real = text_parse.parse_question

    def spy(text, known_items, *, llm=None, timeout_s=None):
        seen.update(known_items=list(known_items), timeout_s=timeout_s, llm=llm)
        return real(text, known_items, llm=llm, timeout_s=timeout_s)

    monkeypatch.setattr(text_parse, "parse_question", spy)
    h = Harness(parser_timeout_s=2.5)
    h.ask("Where are my keys?")
    expected_llm = h.app.state.text if provider == "modal" else None
    assert seen == {"known_items": KNOWN_ITEMS, "timeout_s": 2.5, "llm": expected_llm}


def test_exhausted_answer_is_texts_sentence(h: Harness) -> None:
    h.ask("Where is my wallet?")
    out = h.ask("Those aren't mine")
    assert out["outcome"] == "no_match" and out["answer"] == text_compose.NO_MORE_MATCHES


def test_parser_failure_is_503(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("worker down")

    monkeypatch.setattr(text_parse, "parse_question", boom)
    r = h.client.post(URL, json={"text": "keys?", "input_mode": "typed"}, headers=AUTH)
    assert r.status_code == 503 and r.json()["error"]["code"] == "MODEL_UNAVAILABLE"


@pytest.mark.parametrize(
    "body",
    [
        {"text": "", "input_mode": "typed"},
        {"text": "x" * 501, "input_mode": "typed"},
        {"text": "keys?", "input_mode": "whisper_audio"},
        {"text": "keys?", "input_mode": "typed", "conversation_id": "not-a-uuid"},
        {"text": "keys?", "input_mode": "typed", "extra": 1},
    ],
)
def test_bad_bodies_are_400(h: Harness, body: dict) -> None:
    r = h.client.post(URL, json=body, headers=AUTH)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"


def test_needs_the_token(h: Harness) -> None:
    r = h.client.post(URL, json={"text": "keys?", "input_mode": "typed"})
    assert r.status_code == 401


def test_request_id_header_is_the_response_id(h: Harness) -> None:
    rid = str(uuid4())
    r = h.client.post(
        URL,
        json={"text": "Where are my keys?", "input_mode": "native_text"},
        headers={**AUTH, "X-Request-ID": rid},
    )
    assert r.json()["request_id"] == rid and r.json()["input_mode"] == "native_text"


# ---------------------------------------------------------------- decide() and stores


def test_decide_named_item_with_reply_no_and_pending() -> None:
    search, conv, cid = MemorySearchStore(SEED), MemoryConversationStore(), uuid4()
    conv.set_pending(cid, "keys")
    parsed = ParsedQuestion(intent="find_item", item="wallet", reply="no", parser="llm")
    d = decide(parsed, cid, search, conv)
    assert d.outcome == "answered" and d.item == "wallet" and conv.get_pending(cid) is None


class FakeConn:
    def __init__(self, rows=None, error: Exception | None = None) -> None:
        self.rows, self.error, self.sql = rows, error, []
        self.savepoints = 0

    def transaction(self):
        self.savepoints += 1
        return contextlib.nullcontext()

    def pipeline(self):  # psycopg pipeline mode: same results, fewer round trips (#186)
        return contextlib.nullcontext()

    def execute(self, query, params=None):
        if self.error:
            raise self.error
        self.sql.append((query, params))
        return self

    def fetchone(self):
        return self.rows


def test_pg_conversation_store_sql_and_errors() -> None:
    cid = uuid4()
    conn = FakeConn(rows=("keys",))
    store = PgConversationStore(conn)
    assert store.get_pending(cid) == "keys"
    store.set_pending(cid, " Keys ")
    assert conn.sql[-1][1] == {"conversation_id": cid, "item": "keys"}
    store.set_pending(cid, None)
    assert conn.sql[-1][1]["item"] is None
    assert PgConversationStore(FakeConn(rows=None)).get_pending(cid) is None
    down = PgConversationStore(FakeConn(error=psycopg.OperationalError("down")))
    with pytest.raises(StorageUnavailable):
        down.get_pending(cid)
    with pytest.raises(StorageUnavailable):
        down.set_pending(cid, "keys")


@pytest.mark.parametrize("sql", [conv_mod.UPSERT_PENDING_SQL, conv_mod.GET_PENDING_SQL])
def test_conversation_sql_parses(sql: str) -> None:
    pglast.parse_sql(sql.replace("%(conversation_id)s", "$1").replace("%(item)s", "$2"))


def test_database_without_url_or_unreachable_is_storage_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(StorageUnavailable), Database(load_settings()).stores():
        pass

    def refuse(*args, **kwargs):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(psycopg, "connect", refuse)
    db = Database(load_settings(database_url="postgresql://fake:fake@localhost:1/fake"))
    with pytest.raises(StorageUnavailable), db.stores():
        pass


# ---------------------------------------------------------------- seeded demo rows (#85)


def _seed_candidates() -> list[Candidate]:
    import importlib
    import sys
    from pathlib import Path

    scripts = str(Path(__file__).resolve().parents[2] / "scripts")
    sys.path.insert(0, scripts)  # seed.py imports its sibling db_migrate
    try:
        seed = importlib.import_module("seed")
    finally:
        sys.path.remove(scripts)
    plan = seed.build_plan(NOW)
    rooms = {r.room_id: r.name for r in plan.rooms}
    return [
        Candidate(
            SightingView(
                sighting_id=s.sighting_id,
                item=s.item,
                detail=s.detail,
                room_name=rooms.get(s.room_id),
                room_tentative=s.room_tentative,
                location=s.location,
                first_seen_at=s.first_seen_at,
                seen_at=s.last_seen_at,
            ),
            s.attributes,
        )
        for s in plan.sightings
    ]


def test_seeded_look_alike_remotes_three_rejections() -> None:
    """#50 acceptance on the seed rows: remote, the other remote, no further match."""
    h = Harness()
    h.search = MemorySearchStore(_seed_candidates())
    h.app.state.query_stores = lambda: contextlib.nullcontext((h.search, h.conversations))
    first = h.ask("Where's the remote?")
    second = h.ask("Those aren't mine")
    third = h.ask("Those aren't mine")
    assert "remote" in first["answer"] and "couch" in first["answer"]
    assert "silver remote" in second["answer"] and "TV stand" in second["answer"]
    assert first["sources"][0]["id"] != second["sources"][0]["id"]
    assert (third["outcome"], third["answer"]) == ("no_match", "I don't have another match.")


def test_database_busy_is_storage_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:

    from secondlook_api.store import db as db_mod

    monkeypatch.setattr(db_mod, "LOCK_WAIT_S", 0.05)
    db = Database(load_settings(database_url="postgresql://fake:fake@localhost:1/fake"))
    db._lock.acquire()  # another request holds the connection
    try:
        start = time.monotonic()
        with pytest.raises(StorageUnavailable, match="busy"), db.stores():
            pass
        assert time.monotonic() - start < 1
    finally:
        db._lock.release()


def test_watchdog_cancels_a_hung_query(monkeypatch: pytest.MonkeyPatch) -> None:
    from secondlook_api.store import db as db_mod

    class HungConn:
        closed = broken = False
        cancels = 0

        def cancel_safe(self, timeout=None):
            HungConn.cancels += 1

        def transaction(self):
            return contextlib.nullcontext()

    monkeypatch.setattr(db_mod, "QUERY_BUDGET_S", 0.05)
    db = Database(load_settings(database_url="postgresql://fake:fake@localhost:1/fake"))
    db._conn = HungConn()
    with db.stores():
        time.sleep(0.3)  # a query that hangs past the budget
    assert HungConn.cancels == 1
    with db.stores():
        pass  # fast request: the watchdog is cancelled, nothing sent
    time.sleep(0.1)
    assert HungConn.cancels == 1


# ---------------------------------------------------------------- messages (§5.5)


def test_each_exchange_records_one_message_row(h: Harness) -> None:
    first = h.ask("Where is my remote?")
    second = h.ask("Those aren't mine")
    rows = h.conversations.messages
    assert [m.request_id for m in rows] == [UUID(first["request_id"]), UUID(second["request_id"])]
    m = rows[0]
    assert (m.conversation_id, m.input_mode, m.transcript, m.answer) == (
        UUID(first["conversation_id"]),
        "typed",
        "Where is my remote?",
        first["answer"],
    )
    assert (m.outcome, m.intent, m.item, m.parser) == ("answered", "find_item", "remote", "rules")
    assert m.source_sighting_ids == [UUID(s["id"]) for s in first["sources"]]
    assert m.has_more_matches is first["has_more_matches"] and m.stt_ms is None
    assert m.total_ms is not None and m.total_ms >= 0
    assert rows[1].intent == "reject_match" and rows[1].answer == second["answer"]


def test_message_row_holds_text_only() -> None:
    # §5.5: never audio or image bytes. Every field is text, a UUID, a number or a flag.
    allowed = {str, UUID, int, bool, list, type(None)}
    h = Harness()
    h.ask("Where are my keys?", input_mode="native_text")
    (m,) = h.conversations.messages
    assert m.input_mode == "native_text"
    for name, value in vars(m).items():
        assert type(value) in allowed, name
        assert not isinstance(value, (bytes, bytearray)), name


def test_clarification_row_records_the_suggestion(h: Harness) -> None:
    suggest_keys(h)
    (m,) = h.conversations.messages
    assert (m.outcome, m.suggested_item, m.item, m.search_id) == (
        "needs_clarification",
        "keys",
        "keys",
        None,
    )


def test_unsupported_and_vague_questions_are_recorded(h: Harness) -> None:
    h.ask("Who is this?")
    h.ask("I can't find it.")
    assert [m.outcome for m in h.conversations.messages] == ["unsupported", "needs_clarification"]


def test_storage_failure_records_no_message(h: Harness) -> None:
    def broken(*args):
        raise StorageUnavailable("OperationalError")

    h.search.find_item = broken
    assert h.ask("Where are my keys?")["outcome"] == "storage_unavailable"
    assert h.conversations.messages == []


def test_failed_message_write_keeps_the_answer(h: Harness) -> None:
    # The row is best-effort (Ade on #114): a failed insert never fails the answer.
    def broken(message):
        raise StorageUnavailable("DataError")

    h.conversations.record_message = broken
    out = h.ask("Where is my remote?")
    assert out["outcome"] == "answered" and out["sources"]
    assert h.search.calls  # the search stands


def test_repeated_request_id_keeps_the_first_row(h: Harness) -> None:
    rid = str(uuid4())
    for _ in range(2):
        h.client.post(
            URL,
            json={"text": "Where are my keys?", "input_mode": "typed"},
            headers={**AUTH, "X-Request-ID": rid},
        )
    assert [str(m.request_id) for m in h.conversations.messages] == [rid]


def test_pg_record_message_sql_and_errors() -> None:
    msg = MessageRecord(
        request_id=uuid4(),
        conversation_id=uuid4(),
        input_mode="typed",
        transcript="hi",
        answer="Which item are you looking for?",
        outcome="needs_clarification",
        intent="find_item",
        parser="rules",
    )
    conn = FakeConn()
    PgConversationStore(conn).record_message(msg)
    assert conn.savepoints == 1  # its own savepoint: a failure rolls back the row only
    (ensure, _), (insert, params) = conn.sql
    assert "INSERT INTO conversations" in ensure and insert == INSERT_MESSAGE_SQL
    assert params["request_id"] == msg.request_id and params["answer"] == msg.answer
    with pytest.raises(StorageUnavailable):
        PgConversationStore(FakeConn(error=psycopg.OperationalError("down"))).record_message(msg)


def test_message_sql_names_every_column_once() -> None:
    pglast.parse_sql(re.sub(r"%\(\w+\)s", "NULL", INSERT_MESSAGE_SQL))
    pglast.parse_sql(conv_mod.ENSURE_CONVERSATION_SQL.replace("%(conversation_id)s", "$1"))
    for name in vars(MessageRecord(uuid4(), uuid4(), "typed", "", "a", "answered", "find_item")):
        assert INSERT_MESSAGE_SQL.count(f"%({name})s") == 1, name


def test_database_block_is_one_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    # Search, pending item and message row commit together or roll back together.
    events = []

    class Conn:
        closed = broken = False

        @contextlib.contextmanager
        def transaction(self):
            events.append("begin")
            try:
                yield
            except BaseException:
                events.append("rollback")
                raise
            events.append("commit")

    db = Database(load_settings(database_url="postgresql://fake:fake@localhost:1/fake"))
    db._conn = Conn()
    with db.stores():
        pass
    with pytest.raises(StorageUnavailable), db.stores():
        raise StorageUnavailable("OperationalError")
    assert events == ["begin", "commit", "begin", "rollback"]


def test_pg_record_message_strips_nul() -> None:
    # Valid JSON and allowed by the contract, but Postgres text rejects NUL (Ade on #114).
    nul = chr(0)
    msg = MessageRecord(
        uuid4(), uuid4(), "typed", f"Where are my keys{nul}?", "a", "answered", "find_item"
    )
    conn = FakeConn()
    PgConversationStore(conn).record_message(msg)
    assert conn.sql[1][1]["transcript"] == "Where are my keys?"


def test_nul_in_the_question_is_answered(h: Harness) -> None:
    out = h.ask(f"Where is my remote{chr(0)}?")
    assert out["outcome"] == "answered"


# ---------------------------------------------------------------- failure reasons in logs (#118)


@contextlib.contextmanager
def json_log_lines():
    """The formatted lines the secondlook_api logger writes, through the real JsonFormatter."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger(LOGGER_NAME)
    logger.addHandler(handler)
    lines: list[dict] = []
    try:
        yield lines
    finally:
        logger.removeHandler(handler)
        lines.extend(json.loads(line) for line in stream.getvalue().splitlines() if line)


def test_storage_failure_reason_reaches_the_formatted_log() -> None:
    h = Harness()

    @contextlib.contextmanager
    def down():
        raise StorageUnavailable("OperationalError")
        yield

    h.app.state.query_stores = down
    with json_log_lines() as lines:
        h.ask("Where are my keys?")
    (entry,) = [e for e in lines if e["msg"] == "storage_unavailable"]
    assert entry["stage"] == "search" and entry["error_type"] == "OperationalError"
    assert "Where are my keys" not in json.dumps(lines)  # the question is never logged


def test_parser_failure_reason_reaches_the_formatted_log(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args, **kwargs):
        raise ConnectionError("worker down")

    monkeypatch.setattr(text_parse, "parse_question", boom)
    with json_log_lines() as lines:
        r = h.client.post(URL, json={"text": "keys?", "input_mode": "typed"}, headers=AUTH)
    assert r.status_code == 503
    (entry,) = [e for e in lines if e["msg"] == "parse_failed"]
    assert entry["stage"] == "parse" and entry["error_type"] == "ConnectionError"


def test_message_insert_failure_reason_reaches_the_formatted_log(h: Harness) -> None:
    """Ade on #114 (Minor): the best-effort message insert logs error_type, which the
    JsonFormatter keeps (``error`` was dropped)."""

    def broken(message):
        raise StorageUnavailable("DataError")

    h.conversations.record_message = broken
    with json_log_lines() as lines:
        assert h.ask("Where is my remote?")["outcome"] == "answered"
    (entry,) = [e for e in lines if e["msg"] == "message_not_recorded"]
    assert entry["stage"] == "log" and entry["error_type"] == "DataError"
    assert "Where is my remote" not in json.dumps(lines)  # the question is never logged
