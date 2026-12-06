"""scripts/seed.py and reset.py --session-data without a database (M2-INT-08).

The plan is checked against the contracts and the demo item list (MASTER_SPEC §13.1);
the SQL is parsed with pglast and checked against db/migrations; apply() runs against
a recording fake connection. Nothing connects to a database.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import db_migrate
import pytest
import reset
import seed
from pglast import parse_sql
from pglast.parser import parse_sql_json
from secondlook_shared.contracts import SightingView, VisionSighting

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
KNOWN_ITEMS = ["keys", "wallet", "glasses", "remote", "mug", "phone"]


@pytest.fixture(autouse=True)
def no_connect(monkeypatch: pytest.MonkeyPatch):
    def refuse(url):
        raise AssertionError("tests must not connect")

    monkeypatch.setattr(db_migrate, "connect", refuse)


# ---------------------------------------------------------------- plan


def test_plan_covers_the_demo_items() -> None:
    plan = seed.build_plan(NOW)
    items = {s.item for s in plan.sightings}
    assert items <= set(KNOWN_ITEMS)
    assert {"keys", "wallet", "glasses", "remote"} <= items


def test_plan_rows_validate_against_contracts() -> None:
    plan = seed.build_plan(NOW)
    rooms = {r.room_id: r.name for r in plan.rooms}
    for s in plan.sightings:
        VisionSighting(
            item=s.item,
            detail=s.detail,
            room_id=s.room_id,
            room_tentative=s.room_tentative,
            location=s.location,
            bbox=None,
        )
        SightingView(
            sighting_id=s.sighting_id,
            item=s.item,
            detail=s.detail,
            room_name=rooms.get(s.room_id) if s.room_id else None,
            room_tentative=s.room_tentative,
            location=s.location,
            first_seen_at=s.first_seen_at,
            seen_at=s.last_seen_at,
        )
        assert s.item == s.item.strip().lower()
        assert s.location_norm == " ".join(s.location.lower().split())
        assert len(s.attributes) <= 3


def test_two_remotes_differ_by_a_visible_detail_for_those_arent_mine() -> None:
    remotes = [s for s in seed.build_plan(NOW).sightings if s.item == "remote"]
    assert len(remotes) == 2
    assert remotes[0].detail != remotes[1].detail
    assert remotes[0].location != remotes[1].location


def test_glasses_support_the_attribute_question() -> None:
    glasses = [s for s in seed.build_plan(NOW).sightings if s.item == "glasses"]
    red = [g for g in glasses if "red" in g.attributes]
    other = [g for g in glasses if "red" not in g.attributes]
    assert red and other
    # The red pair is not simply the newest, so attribute ranking is what finds it.
    assert max(o.last_seen_at for o in other) > red[0].last_seen_at


def test_times_are_consistent_and_inside_the_session() -> None:
    plan = seed.build_plan(NOW)
    frames = {f.frame_id: f for f in plan.frames}
    sess = plan.session
    assert sess.started_at < sess.ended_at <= NOW
    for s in plan.sightings:
        assert s.first_seen_at <= s.last_seen_at <= NOW
        assert frames[s.frame_id].captured_at == s.first_seen_at
        assert frames[s.last_frame_id].captured_at == s.last_seen_at
    for f in plan.frames:
        assert sess.started_at <= f.captured_at <= sess.ended_at
        assert f.session_id == sess.session_id


def test_ids_are_stable_across_runs() -> None:
    a, b = seed.build_plan(NOW), seed.build_plan(datetime(2027, 1, 1, tzinfo=UTC))
    assert [s.sighting_id for s in a.sightings] == [s.sighting_id for s in b.sightings]
    assert [r.room_id for r in a.rooms] == [r.room_id for r in b.rooms]
    ids = [s.sighting_id for s in a.sightings] + [f.frame_id for f in a.frames]
    assert len(ids) == len(set(ids))
    assert all(i.version == 4 or i.version == 5 for i in ids)


def test_plan_rejects_naive_now() -> None:
    with pytest.raises(ValueError):
        seed.build_plan(datetime(2026, 12, 6, 15, 0))


# ---------------------------------------------------------------- apply with a fake connection


class FakeTx:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.in_tx += 1
        return self

    def __exit__(self, *exc):
        self.conn.in_tx -= 1
        return False


class FakeConn:
    def __init__(self):
        self.calls: list[tuple[str, object]] = []
        self.in_tx = 0

    def transaction(self):
        return FakeTx(self)

    def execute(self, query, params=None):
        assert self.in_tx, "seed SQL must run in one transaction"
        self.calls.append((query if isinstance(query, str) else "<composed>", params))

        class C:
            rowcount = 1

            def fetchall(self_inner):
                return []

        return C()


def test_apply_writes_in_dependency_order_in_one_transaction() -> None:
    conn = FakeConn()
    plan = seed.build_plan(NOW)
    counts = seed.apply_plan(conn, plan)
    names = [seed.SQL_NAMES.get(q, q) for q, _ in conn.calls]
    first = {n: names.index(n) for n in set(names)}
    assert first["delete_seed_sightings"] < first["insert_room"]
    assert (
        first["insert_room"]
        < first["insert_session"]
        < first["insert_frame"]
        < first["insert_sighting"]
    )
    assert counts == {
        "rooms": len(plan.rooms),
        "sessions": 1,
        "frames": len(plan.frames),
        "sightings": len(plan.sightings),
    }
    # Every insert is parameterized with the plan's values.
    sighting_params = [p for q, p in conn.calls if seed.SQL_NAMES.get(q) == "insert_sighting"]
    assert {p["sighting_id"] for p in sighting_params} == {s.sighting_id for s in plan.sightings}


def test_clear_session_data_deletes_children_first_and_keeps_rooms() -> None:
    conn = FakeConn()
    seed.clear_session_data(conn)
    names = [seed.SQL_NAMES[q] for q, _ in conn.calls]
    assert names == [
        "clear_messages",
        "clear_searches",
        "clear_conversations",
        "clear_sightings",
        "clear_frames",
        "clear_sessions",
    ]
    assert not any("rooms" in q for q, _ in conn.calls)


# ---------------------------------------------------------------- CLI guards


@pytest.mark.parametrize("schema", ["auth", "storage", "", "test; drop"])
def test_seed_refuses_unknown_schema(schema: str) -> None:
    with pytest.raises(SystemExit):
        seed.main(["--schema", schema])


def test_seed_requires_an_explicit_schema() -> None:
    with pytest.raises(SystemExit):
        seed.main([])


def test_seed_without_database_url_exits_without_connecting(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="DATABASE_URL"):
        seed.main(["--schema", "test"])


def test_reset_session_data_without_database_url_exits(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="DATABASE_URL"):
        reset.main(["--session-data", "--schema", "public", "--yes"])


def test_reset_session_data_on_public_needs_yes(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake:fake@localhost:1/fake")
    monkeypatch.chdir(tmp_path)
    assert reset.main(["--session-data", "--schema", "public"]) == 2  # refused before connecting
    assert "--yes" in capsys.readouterr().err


def test_reset_session_data_refuses_unknown_schema() -> None:
    with pytest.raises(SystemExit):
        reset.main(["--session-data", "--schema", "auth"])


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
    cols: dict[str, set[str]] = {}
    for stmt in json.loads(parse_sql_json(INIT.read_text(encoding="utf-8")))["stmts"]:
        create = stmt["stmt"].get("CreateStmt")
        if create:
            cols[create["relation"]["relname"]] = {
                e["ColumnDef"]["colname"] for e in create.get("tableElts", []) if "ColumnDef" in e
            }
    return cols


@pytest.mark.parametrize("name", sorted(seed.SQL_NAMES.values()))
def test_seed_sql_parses_and_uses_known_columns(name: str) -> None:
    sql = next(k for k, v in seed.SQL_NAMES.items() if v == name)
    parseable = re.sub(r"%\((\w+)\)s", "NULL", sql)
    parse_sql(parseable)
    tree = json.loads(parse_sql_json(parseable))
    cols = _migration_columns()
    tables = {n["relname"] for n in _walk(tree) if "relname" in n}
    assert tables and tables <= set(cols), tables - set(cols)
    known = set().union(*(cols[t] for t in tables))
    for node in _walk(tree):
        if "ColumnRef" in node:
            parts = [f["String"]["sval"] for f in node["ColumnRef"]["fields"] if "String" in f]
            if parts:
                assert parts[-1] in known, parts
        if "ResTarget" in node and node["ResTarget"].get("name"):
            assert node["ResTarget"]["name"] in known


def test_seed_sql_is_schema_neutral() -> None:
    for sql in seed.SQL_NAMES:
        assert "public." not in sql and "test." not in sql
