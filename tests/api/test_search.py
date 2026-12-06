"""Search, active search and continuation (M2-INT-05, MASTER_SPEC §7.7, §13.1).

Offline: pure ranking/continuation logic, a scripted fake connection for the store,
and the store's SQL parsed with pglast and checked against db/migrations. No database.
"""

import contextlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from pglast import parse_sql
from pglast.parser import parse_sql_json
from secondlook_api.store import search as S
from secondlook_shared.contracts import SightingView

T0 = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
CONV = UUID("00000000-0000-4000-8000-0000000000c1")


def sid(n: int) -> UUID:
    return UUID(f"00000000-0000-4000-8000-{n:012x}")


def cand(
    n: int,
    *,
    item: str = "keys",
    detail: str | None = None,
    room: str | None = "Kitchen",
    location: str = "on the counter",
    minutes: int = 0,
    attributes: tuple[str, ...] = (),
    tentative: bool = False,
) -> S.Candidate:
    seen = T0 + timedelta(minutes=minutes)
    return S.Candidate(
        view=SightingView(
            sighting_id=sid(n),
            item=item,
            detail=detail,
            room_name=room,
            room_tentative=tentative,
            location=location,
            first_seen_at=seen - timedelta(seconds=30),
            seen_at=seen,
        ),
        attributes=attributes,
    )


# ---------------------------------------------------------------- item forms (§13.1)


@pytest.mark.parametrize(
    ("item", "forms"),
    [
        ("key", ("key", "keys")),
        ("keys", ("keys", "key")),
        ("wallet", ("wallet", "wallets")),
        ("remotes", ("remotes", "remote")),
        ("remote", ("remote", "remotes")),
        ("glasses", ("glasses",)),  # eyewear: never "glass"
        ("glass", ("glass",)),  # a drinking glass never matches eyewear
        ("box", ("box", "boxes")),
        ("boxes", ("boxes", "box")),
        ("battery", ("battery", "batteries")),
        ("batteries", ("batteries", "battery")),
        ("phone", ("phone", "phones")),
        ("mug", ("mug", "mugs")),
        ("  Keys ", ("keys", "key")),
        ("scissors", ("scissors",)),
        # Several words: only the last word changes (Yosief on #82).
        ("water bottle", ("water bottle", "water bottles")),
        ("water bottles", ("water bottles", "water bottle")),
        ("  Water Bottle ", ("water bottle", "water bottles")),
        ("car keys", ("car keys", "car key")),
        ("reading glasses", ("reading glasses",)),
        ("wine glass", ("wine glass",)),
        ("lens", ("lens", "lenses")),
        ("lenses", ("lenses", "lens")),
        ("contact lenses", ("contact lenses", "contact lens")),
        ("knives", ("knives", "knife")),
    ],
)
def test_item_forms(item: str, forms: tuple[str, ...]) -> None:
    assert S.item_forms(item) == forms


def test_item_forms_rejects_empty() -> None:
    with pytest.raises(ValueError):
        S.item_forms("  ")


# ---------------------------------------------------------------- ranking (§7.7 order)


def test_rank_attribute_match_then_newest_then_id() -> None:
    a = cand(3, minutes=5)
    b = cand(2, minutes=9)
    c = cand(1, minutes=9)  # same time as b: lower id first
    d = cand(4, minutes=1, attributes=("red",))
    e = cand(5, minutes=0, detail="red frame")  # match via detail text
    ranked = S.rank([a, b, c, d, e], ["red"])
    assert [x.view.sighting_id for x in ranked] == [sid(4), sid(5), sid(1), sid(2), sid(3)]


def test_rank_without_attributes_is_newest_first() -> None:
    ranked = S.rank([cand(1, minutes=1), cand(2, minutes=3), cand(3, minutes=2)], [])
    assert [x.view.sighting_id for x in ranked] == [sid(2), sid(3), sid(1)]


def test_attribute_match_is_whole_word_and_case_insensitive() -> None:
    assert S.attribute_score(cand(1, detail="Red case"), ["red"]) == 1
    assert S.attribute_score(cand(1, detail="reddish case"), ["red"]) == 0
    assert S.attribute_score(cand(1, attributes=("Black",), detail="red"), ["black", "red"]) == 2


# ---------------------------------------------------------------- continuation (pure)


def views(*cs: S.Candidate) -> dict[UUID, SightingView]:
    return {c.view.sighting_id: c.view for c in cs}


def test_next_offer_first_then_skips_identical_spoken_answers() -> None:
    a = cand(1, minutes=9)
    a_again = cand(2, minutes=8)  # same item, detail, room, location -> same sentence
    b = cand(3, minutes=7, location="on the shelf")
    vs = views(a, a_again, b)
    order = [sid(1), sid(2), sid(3)]

    first = S.next_offer(order, [], vs)
    assert first.sighting_id == sid(1) and first.has_more

    second = S.next_offer(order, [sid(1)], vs)
    assert second.sighting_id == sid(3)  # sid(2) skipped: identical answer
    assert not second.has_more

    third = S.next_offer(order, [sid(1), sid(3)], vs)
    assert third.sighting_id is None and not third.has_more


def test_spoken_key_normalizes_case_and_space_and_includes_detail_and_room() -> None:
    k = S.spoken_key
    assert k(cand(1, location="On the  counter").view) == k(cand(2, location="on the counter").view)
    assert k(cand(1, detail="red").view) != k(cand(2, detail="blue").view)
    assert k(cand(1, room="Kitchen").view) != k(cand(2, room=None).view)
    assert k(cand(1, item="key").view) != k(cand(2, item="keys").view)


def test_next_offer_skips_vanished_sightings() -> None:
    b = cand(2)
    out = S.next_offer([sid(1), sid(2)], [], views(b))
    assert out.sighting_id == sid(2)


def test_next_offer_empty_list() -> None:
    out = S.next_offer([], [], {})
    assert out.sighting_id is None and not out.has_more


# ---------------------------------------------------------------- store with a fake connection


class FakeCursor:
    def __init__(self, rows: list[tuple]) -> None:
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class FakeTx:
    def __init__(self, conn: "FakeConn") -> None:
        self.conn = conn

    def __enter__(self):
        self.conn.tx_depth += 1
        return self

    def __exit__(self, *exc):
        self.conn.tx_depth -= 1
        return False


class FakeConn:
    """Interprets exactly the store's SQL constants against in-memory tables."""

    def __init__(self, sightings: list[S.Candidate]) -> None:
        self.sightings = {c.view.sighting_id: c for c in sightings}
        self.searches: list[dict] = []
        self.conversations: set[UUID] = set()
        self.log: list[str] = []
        self.tx_depth = 0
        self.fail_with: Exception | None = None
        # Runs once just before the next insert_search: lets a test interleave a second
        # request at the point where the race happens (after deactivate, before insert).
        self.before_insert = None

    def transaction(self) -> FakeTx:
        return FakeTx(self)

    def pipeline(self):  # psycopg pipeline mode: same results, fewer round trips (#186)
        return contextlib.nullcontext()

    def _row(self, c: S.Candidate) -> tuple:
        v = c.view
        return (
            v.sighting_id,
            v.item,
            v.detail,
            v.room_name,
            v.room_tentative,
            v.location,
            v.first_seen_at,
            v.seen_at,
            list(c.attributes),
        )

    def execute(self, sql: str, params: dict) -> FakeCursor:
        assert self.tx_depth > 0, "store SQL must run inside a transaction"
        if self.fail_with is not None:
            raise self.fail_with
        name = S.SQL_NAMES[sql]
        self.log.append(name)
        if name == "ensure_conversation":
            self.conversations.add(params["conversation_id"])
            return FakeCursor([])
        if name == "lock_conversation":
            cid = params["conversation_id"]
            return FakeCursor([(cid,)] if cid in self.conversations else [])
        if name == "candidates":
            rows = [self._row(c) for c in self.sightings.values() if c.view.item in params["forms"]]
            return FakeCursor(rows)
        if name == "views":
            ids = set(params["ids"])
            return FakeCursor([self._row(c) for i, c in self.sightings.items() if i in ids])
        if name == "deactivate":
            for s in self.searches:
                if s["conversation_id"] == params["conversation_id"]:
                    s["active"] = False
            return FakeCursor([])
        if name == "insert_search":
            assert params["conversation_id"] in self.conversations
            hook, self.before_insert = self.before_insert, None
            if hook is not None:
                hook()
            row = {
                "search_id": sid(1000 + len(self.searches)),
                "conversation_id": params["conversation_id"],
                "item": params["item"],
                "attributes": params["attributes"],
                "candidate_ids": list(params["candidate_ids"]),
                "offered_ids": list(params["offered_ids"]),
                "active": True,
            }
            if any(
                s["active"] for s in self.searches if s["conversation_id"] == row["conversation_id"]
            ):
                raise psycopg.errors.UniqueViolation("searches_one_active")
            self.searches.append(row)
            return FakeCursor([(row["search_id"],)])
        if name == "active_search":
            rows = [
                (s["search_id"], s["item"], s["attributes"], s["candidate_ids"], s["offered_ids"])
                for s in self.searches
                if s["conversation_id"] == params["conversation_id"] and s["active"]
            ]
            return FakeCursor(rows)
        if name == "record_offer":
            for s in self.searches:
                if s["search_id"] == params["search_id"]:
                    s["offered_ids"].append(params["sighting_id"])
            return FakeCursor([])
        raise AssertionError(name)


def test_find_item_creates_frozen_search_and_offers_first() -> None:
    conn = FakeConn(
        [cand(1, minutes=1), cand(2, minutes=5, location="on the shelf"), cand(9, item="wallet")]
    )
    store = S.SearchStore(conn)
    r = store.find_item(CONV, "key", [])  # singular question matches "keys" sightings
    assert r.kind == "answered"
    assert r.view is not None and r.view.sighting_id == sid(2)
    assert r.has_more
    s = conn.searches[0]
    assert s["candidate_ids"] == [sid(2), sid(1)]
    assert s["offered_ids"] == [sid(2)]
    assert s["item"] == "key"


@pytest.mark.parametrize(
    ("saved", "asked"),
    [
        ("water bottle", "water bottles"),
        ("water bottles", "water bottle"),
        ("lens", "lenses"),
        ("lenses", "lens"),
        ("contact lens", "contact lenses"),
    ],
)
def test_find_item_matches_singular_and_plural_labels(saved: str, asked: str) -> None:
    # Yosief on #82: both directions used to return no_match for multiword labels and lens.
    store = S.SearchStore(FakeConn([cand(1, item=saved)]))
    r = store.find_item(CONV, asked, [])
    assert r.kind == "answered" and r.view.sighting_id == sid(1)


def test_find_item_keeps_glass_and_glasses_apart() -> None:
    store = S.SearchStore(FakeConn([cand(1, item="glasses"), cand(2, item="wine glass")]))
    assert store.find_item(CONV, "glass", []).kind == "no_match"
    assert store.find_item(CONV, "wine glasses", []).kind == "no_match"
    assert store.find_item(CONV, "glasses", []).view.sighting_id == sid(1)
    assert store.find_item(CONV, "wine glass", []).view.sighting_id == sid(2)


def test_find_item_no_match_still_replaces_active_search() -> None:
    conn = FakeConn([cand(1)])
    store = S.SearchStore(conn)
    store.find_item(CONV, "keys", [])
    r = store.find_item(CONV, "umbrella", [])
    assert r.kind == "no_match" and r.view is None and not r.has_more
    assert [s["active"] for s in conn.searches] == [False, True]
    # Rejecting after a no-match search: nothing was offered, so ask which item (§7.7),
    # and the earlier keys search is not resumed.
    r = store.reject_match(CONV)
    assert r.kind == "needs_item" and r.view is None


def test_reject_match_walks_distinct_entries_then_exhausts() -> None:
    conn = FakeConn(
        [
            cand(
                1,
                item="remote",
                detail="black",
                room="Living room",
                location="on the couch",
                minutes=9,
            ),
            cand(
                2,
                item="remote",
                detail="black",
                room="Living room",
                location="on the couch",
                minutes=8,
            ),
            cand(
                3,
                item="remote",
                detail="silver",
                room="Living room",
                location="on the shelf",
                minutes=7,
            ),
        ]
    )
    store = S.SearchStore(conn)
    assert store.find_item(CONV, "remote", []).view.sighting_id == sid(1)
    r2 = store.reject_match(CONV)
    assert r2.kind == "answered" and r2.view.sighting_id == sid(3) and not r2.has_more
    r3 = store.reject_match(CONV)
    assert r3.kind == "exhausted" and r3.view is None
    # Exhausted stays exhausted; history is not hidden or changed.
    assert store.reject_match(CONV).kind == "exhausted"
    assert set(conn.sightings) == {sid(1), sid(2), sid(3)}


def test_reject_match_without_active_search_asks_which_item() -> None:
    store = S.SearchStore(FakeConn([cand(1)]))
    r = store.reject_match(CONV)
    assert r.kind == "needs_item" and r.view is None


def test_new_item_replaces_active_search() -> None:
    conn = FakeConn([cand(1), cand(2, item="wallet")])
    store = S.SearchStore(conn)
    store.find_item(CONV, "keys", [])
    r = store.find_item(CONV, "wallet", [])
    assert r.view.sighting_id == sid(2)
    assert store.reject_match(CONV).kind == "exhausted"  # continues the wallet search, not keys


def test_frozen_order_ignores_newer_sightings() -> None:
    conn = FakeConn([cand(1, minutes=1), cand(2, minutes=0, location="on the shelf")])
    store = S.SearchStore(conn)
    store.find_item(CONV, "keys", [])
    # A newer sighting arrives after the search was created: not part of this search.
    newer = cand(3, minutes=30, location="in the bowl")
    conn.sightings[newer.view.sighting_id] = newer
    r = store.reject_match(CONV)
    assert r.view.sighting_id == sid(2)


def test_searches_are_per_conversation() -> None:
    other = UUID("00000000-0000-4000-8000-0000000000c2")
    conn = FakeConn([cand(1)])
    store = S.SearchStore(conn)
    store.find_item(CONV, "keys", [])
    assert store.reject_match(other).kind == "needs_item"


def test_attributes_shape_the_frozen_order() -> None:
    conn = FakeConn(
        [
            cand(1, item="glasses", minutes=9, detail="black frame"),
            cand(2, item="glasses", minutes=1, detail="red frame"),
        ]
    )
    store = S.SearchStore(conn)
    r = store.find_item(CONV, "glasses", ["red"])
    assert r.view.sighting_id == sid(2) and r.has_more


def test_storage_errors_propagate_for_storage_unavailable() -> None:
    conn = FakeConn([cand(1)])
    conn.fail_with = OSError("connection refused")
    with pytest.raises(S.StorageUnavailable):
        S.SearchStore(conn).find_item(CONV, "keys", [])


def test_search_transitions_lock_the_conversation_first() -> None:
    conn = FakeConn([cand(1), cand(2, location="on the shelf")])
    store = S.SearchStore(conn)
    store.find_item(CONV, "keys", [])
    assert conn.log[:2] == ["ensure_conversation", "lock_conversation"]
    assert conn.log.index("lock_conversation") < conn.log.index("deactivate")
    conn.log.clear()
    store.reject_match(CONV)
    assert conn.log[0] == "lock_conversation"


def test_concurrent_find_item_retries_instead_of_storage_error() -> None:
    """Two requests on one conversation (scripted interleaving on shared state): the
    second commits its search between the first's deactivate and insert. The first hits
    searches_one_active, retries, and wins; one active search remains."""
    conn = FakeConn([cand(1), cand(9, item="wallet")])
    first, second = S.SearchStore(conn), S.SearchStore(conn)
    conn.before_insert = lambda: second.find_item(CONV, "wallet", [])
    r = first.find_item(CONV, "keys", [])
    assert r.kind == "answered" and r.item == "keys"
    active = [s for s in conn.searches if s["active"]]
    assert [s["item"] for s in active] == ["keys"]
    assert conn.log.count("insert_search") == 3  # first's failed insert, second's, first's retry


def test_find_item_gives_up_after_repeated_collisions() -> None:
    conn = FakeConn([cand(1)])
    store = S.SearchStore(conn)
    calls = 0

    def collide() -> None:
        nonlocal calls
        calls += 1
        conn.searches.append(
            {
                "search_id": sid(2000 + calls),
                "conversation_id": CONV,
                "item": "other",
                "attributes": [],
                "candidate_ids": [],
                "offered_ids": [],
                "active": True,
            }
        )
        if calls < S.FIND_ATTEMPTS:
            conn.before_insert = collide

    conn.before_insert = collide
    with pytest.raises(S.StorageUnavailable, match="UniqueViolation"):
        store.find_item(CONV, "keys", [])
    assert calls == S.FIND_ATTEMPTS


# ---------------------------------------------------------------- SQL vs migration


ROOT = Path(__file__).resolve().parents[2]
INIT = min((ROOT / "db" / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql"))


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _migration_columns() -> dict[str, set[str]]:
    import json

    cols: dict[str, set[str]] = {}
    tree = json.loads(parse_sql_json(INIT.read_text(encoding="utf-8")))
    for stmt in tree["stmts"]:
        create = stmt["stmt"].get("CreateStmt")
        if not create:
            continue
        table = create["relation"]["relname"]
        cols[table] = {
            e["ColumnDef"]["colname"] for e in create.get("tableElts", []) if "ColumnDef" in e
        }
    return cols


def _as_parseable(sql: str) -> str:
    import re

    return re.sub(r"%\((\w+)\)s", "NULL", sql)


@pytest.mark.parametrize("name", sorted(set(S.SQL_NAMES.values())))
def test_store_sql_parses_and_uses_known_tables_and_columns(name: str) -> None:
    import json

    sql = next(k for k, v in S.SQL_NAMES.items() if v == name)
    parse_sql(_as_parseable(sql))  # raises on a syntax error
    tree = json.loads(parse_sql_json(_as_parseable(sql)))
    cols = _migration_columns()
    tables = {n["relname"] for n in _walk(tree) if "relname" in n}
    assert tables <= set(cols), tables - set(cols)
    known = set().union(*(cols[t] for t in tables))
    for node in _walk(tree):
        ref = node.get("ColumnRef")
        if ref:
            name_parts = [f["String"]["sval"] for f in ref["fields"] if "String" in f]
            if name_parts:
                assert name_parts[-1] in known, f"{name_parts[-1]} not a column of {sorted(tables)}"


def test_store_sql_is_schema_neutral_and_parameterized() -> None:
    for sql in S.SQL_NAMES:
        assert "public." not in sql and "test." not in sql
        assert "{" not in sql  # no string formatting of values
