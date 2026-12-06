"""Offline checks of db/migrations (M1-INT-03): parse, idempotent shape, no media, enums.

The SQL is parsed with pglast (the real PostgreSQL parser); nothing connects to a database.
"""

import json
import re
import types
import typing
from functools import cache
from pathlib import Path

import pytest
from pglast import parse_plpgsql, parse_sql
from pglast.parser import parse_sql_json
from secondlook_shared import contracts
from secondlook_shared.contracts import _base as caps

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = sorted((ROOT / "db" / "migrations").glob("[0-9][0-9][0-9][0-9]_*.sql"))
INIT = MIGRATIONS[0]

EXPECTED_TABLES = {
    "schema_migrations",
    "rooms",
    "room_references",
    "reference_state",
    "capture_sessions",
    "frames",
    "sightings",
    "conversations",
    "searches",
    "messages",
}


@cache
def sql_text(path=INIT) -> str:
    return path.read_text(encoding="utf-8")


@cache
def statements(path=INIT) -> list[tuple[str, object]]:
    """(statement source, AST node) for each top-level statement."""
    src = sql_text(path)
    return [
        (src[r.stmt_location : r.stmt_location + r.stmt_len], r.stmt) for r in parse_sql(src)
    ]


def of_type(name: str) -> list[tuple[str, object]]:
    return [(s, n) for s, n in statements() if type(n).__name__ == name]


def walk(node):
    """Yield every dict in a parsed JSON tree."""
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def plpgsql_statements() -> list[str]:
    """SQL statements embedded in DO blocks and function bodies."""
    out = []
    for src, node in statements():
        if type(node).__name__ in ("DoStmt", "CreateFunctionStmt"):
            for d in walk(parse_plpgsql(src)):
                expr = d.get("PLpgSQL_expr")
                if expr and expr.get("parseMode", 0) == 0:
                    out.append(expr["query"])
    return out


def tables() -> dict[str, object]:
    return {n.relation.relname: n for _, n in of_type("CreateStmt")}


def columns() -> dict[tuple[str, str], object]:
    out = {}
    for table, node in tables().items():
        for elt in node.tableElts:
            if type(elt).__name__ == "ColumnDef":
                out[(table, elt.colname)] = elt
    return out


def not_null(coldef) -> bool:
    return any(c.contype.name == "CONSTR_NOTNULL" for c in coldef.constraints or ())


def type_name(coldef) -> str:
    name = coldef.typeName.names[-1].sval
    return name + "[]" if coldef.typeName.arrayBounds else name


@cache
def sql_enums() -> dict[str, tuple[str, ...]]:
    found = {}
    for stmt in plpgsql_statements():
        (raw,) = parse_sql(stmt)
        if type(raw.stmt).__name__ == "CreateEnumStmt":
            found[raw.stmt.typeName[-1].sval] = tuple(v.sval for v in raw.stmt.vals)
    return found


# ---------------------------------------------------------------- parsing and shape


def test_there_is_an_init_migration() -> None:
    assert INIT.name == "0001_init.sql"


@pytest.mark.parametrize("path", MIGRATIONS, ids=lambda p: p.name)
def test_every_statement_parses(path) -> None:
    stmts = parse_sql(sql_text(path))
    assert stmts, "no statements"
    json.loads(parse_sql_json(sql_text(path)))


def test_embedded_plpgsql_parses() -> None:
    embedded = plpgsql_statements()
    assert len(embedded) >= 7  # one CREATE TYPE per enum
    for stmt in embedded:
        parse_sql(stmt)


def test_creates_every_table() -> None:
    assert set(tables()) == EXPECTED_TABLES


def test_idempotent_shape() -> None:
    """Every statement can run twice: IF NOT EXISTS, OR REPLACE, guarded DO, no DROP."""
    allowed = {
        "DoStmt",
        "CreateStmt",
        "IndexStmt",
        "CreateFunctionStmt",
        "CreateTrigStmt",
        "AlterTableStmt",
        "InsertStmt",
    }
    for src, node in statements():
        kind = type(node).__name__
        assert kind in allowed, f"unexpected statement {kind}: {src[:60]}"
        if kind in ("CreateStmt", "IndexStmt"):
            assert node.if_not_exists, src[:60]
        if kind in ("CreateFunctionStmt", "CreateTrigStmt"):
            assert node.replace, src[:60]
        if kind == "InsertStmt":
            assert node.onConflictClause is not None, src[:60]
        if kind == "AlterTableStmt":
            assert re.fullmatch(r"ALTER TABLE \w+ ENABLE ROW LEVEL SECURITY", src), src
    for stmt in plpgsql_statements():
        assert stmt.startswith("CREATE TYPE "), stmt[:60]


def test_enum_creation_is_guarded_per_schema() -> None:
    for src, node in of_type("DoStmt")[1:]:
        assert "IF NOT EXISTS" in src and "n.nspname = current_schema()" in src, src[:80]


def test_no_schema_qualified_names() -> None:
    """search_path decides the schema, so one file serves public and test (O10)."""
    tree = json.loads(parse_sql_json(sql_text()))
    for d in walk(tree):
        rv = d.get("RangeVar")
        if rv:
            assert "schemaname" not in rv, rv
    assert not re.search(r"\b(public|test)\.\w", sql_text())


def test_no_pgvector_or_extension_required() -> None:
    assert "CREATE EXTENSION" not in sql_text().upper()
    assert not any(type_name(c) == "vector" for c in columns().values())


def test_every_table_has_rls_enabled() -> None:
    enabled = {
        re.fullmatch(r"ALTER TABLE (\w+) ENABLE ROW LEVEL SECURITY", s).group(1)
        for s, _ in of_type("AlterTableStmt")
    }
    assert enabled == EXPECTED_TABLES


def test_times_are_timestamptz() -> None:
    for (table, col), c in columns().items():
        if col.endswith("_at"):
            assert type_name(c) == "timestamptz", (table, col)
    assert "timestamp " not in sql_text().lower().replace("timestamptz", "")


# ---------------------------------------------------------------- privacy (§10, P7)

MEDIA_NAME = re.compile(
    r"image|img|photo|picture|thumb|jpe?g|png|audio|sound|voice|wav|m4a|mp3|"
    r"frame_bytes|bytes|blob|base64|_url$|uri",
    re.IGNORECASE,
)
BINARY_TYPES = {"bytea", "oid", "lo"}


def test_no_bytea_anywhere() -> None:
    assert not re.search(r"\bbytea\b", sql_text(), re.IGNORECASE)


def test_no_binary_or_media_columns() -> None:
    for (table, col), c in columns().items():
        assert type_name(c).rstrip("[]") not in BINARY_TYPES, (table, col)
        assert not MEDIA_NAME.search(col), f"{table}.{col} looks like image/audio data"


def test_embeddings_are_float_arrays_not_images() -> None:
    c = columns()[("room_references", "embedding")]
    assert type_name(c) == "float4[]"


# ---------------------------------------------------------------- contracts mirror (§7.5)

# Each contract Literal field stored in the DB → the column that stores it.
STORED = {
    ("FrameAccepted", "status"): ("frames", "status"),
    ("FrameAnalysis", "status"): ("frames", "status"),
    ("ScreeningDecision", "reason"): ("frames", "screening_reason"),
    ("ParsedQuestion", "intent"): ("messages", "intent"),
    ("AssistantResponse", "intent"): ("messages", "intent"),
    ("AssistantResponse", "outcome"): ("messages", "outcome"),
    ("AssistantResponse", "input_mode"): ("messages", "input_mode"),
    ("QueryText", "input_mode"): ("messages", "input_mode"),
    ("ParsedQuestion", "reply"): ("messages", "reply"),
    ("ParsedQuestion", "parser"): ("messages", "parser"),
}
# Literal fields deliberately not stored, with the reason.
NOT_STORED = {
    ("Source", "type"): "always 'sighting'; stored as messages.source_sighting_ids",
    ("ErrorDetail", "code"): "API error responses are not persisted",
}


def literal_values(tp) -> set[str] | None:
    if typing.get_origin(tp) is typing.Literal:
        return set(typing.get_args(tp))
    if typing.get_origin(tp) in (typing.Union, types.UnionType, typing.Annotated):
        found = set()
        for arg in typing.get_args(tp):
            found |= literal_values(arg) or set()
        return found or None
    return None


def contract_literals() -> dict[tuple[str, str], set[str]]:
    out = {}
    for name in contracts.__all__:
        model = getattr(contracts, name)
        if isinstance(model, type) and issubclass(model, contracts.ContractModel):
            for field, info in model.model_fields.items():
                values = literal_values(info.annotation)
                if values:
                    out[(name, field)] = values
    return out


def test_every_contract_literal_is_mapped_or_excluded() -> None:
    found = set(contract_literals())
    assert found == set(STORED) | set(NOT_STORED)


@pytest.mark.parametrize("key", sorted(STORED), ids=lambda k: ".".join(k))
def test_contract_values_are_in_the_sql_enum(key) -> None:
    table, col = STORED[key]
    enum = type_name(columns()[(table, col)])
    assert enum in sql_enums(), f"{table}.{col} is {enum}, not an enum"
    assert contract_literals()[key] <= set(sql_enums()[enum])


def test_sql_enums_have_no_extra_values() -> None:
    """Each SQL enum equals the union of the contract Literals stored in it."""
    literals = contract_literals()
    union: dict[str, set[str]] = {}
    for key, (table, col) in STORED.items():
        union.setdefault(type_name(columns()[(table, col)]), set()).update(literals[key])
    assert union == {k: set(v) for k, v in sql_enums().items()}


def test_frame_status_enum_matches_contract_order() -> None:
    assert sql_enums()["frame_status"] == typing.get_args(contracts.FrameStatus)


# (table, column, cap): the column's CHECK names the contract's length cap.
LENGTH_CAPS = [
    ("rooms", "name", caps.ROOM_NAME_MAX_LENGTH),
    ("sightings", "item", caps.ITEM_MAX_LENGTH),
    ("sightings", "detail", caps.DETAIL_MAX_LENGTH),
    ("sightings", "location", caps.LOCATION_MAX_LENGTH),
    ("searches", "item", caps.ITEM_MAX_LENGTH),
    ("conversations", "pending_item", caps.ITEM_MAX_LENGTH),
    ("messages", "item", caps.ITEM_MAX_LENGTH),
    ("messages", "suggested_item", caps.ITEM_MAX_LENGTH),
    ("messages", "transcript", caps.TRANSCRIPT_MAX_LENGTH),
    ("messages", "answer", caps.ANSWER_MAX_LENGTH),
    ("frames", "error", caps.ERROR_MESSAGE_MAX_LENGTH),
    ("frames", "model", caps.MODEL_NAME_MAX_LENGTH),
    ("room_references", "model", caps.MODEL_NAME_MAX_LENGTH),
]


def column_source(table: str, col: str) -> str:
    (src,) = [s for s, n in of_type("CreateStmt") if n.relation.relname == table]
    (line,) = [ln for ln in src.splitlines() if re.match(rf"\s+{col}\s", ln)]
    return line


@pytest.mark.parametrize("table,col,cap", LENGTH_CAPS, ids=lambda v: str(v))
def test_length_caps_match_contracts(table, col, cap) -> None:
    line = column_source(table, col)
    assert re.search(rf"char_length\({col}\) (BETWEEN 1 AND|<=) {cap}\)", line), line


@pytest.mark.parametrize("table", ["sightings", "searches", "messages"])
def test_attribute_lists_capped(table) -> None:
    assert f"cardinality(attributes) <= {caps.MAX_ATTRIBUTES}" in column_source(
        table, "attributes"
    )


def test_items_must_be_normalized() -> None:
    for table, col in [("sightings", "item"), ("messages", "item"), ("searches", "item")]:
        assert f"{col} = lower(btrim({col}))" in column_source(table, col)


def test_sighting_shape_mirrors_contract() -> None:
    cols = {c for t, c in columns() if t == "sightings"}
    vision = set(contracts.VisionSighting.model_fields)
    view = set(contracts.SightingView.model_fields) - {"room_name", "seen_at"}
    assert vision <= cols and view <= cols
    assert {"last_seen_at", "first_seen_at", "frame_id", "session_id"} <= cols
    assert not_null(columns()[("sightings", "location")])
    assert not not_null(columns()[("sightings", "room_id")])  # null: doorway or deleted room
    assert not not_null(columns()[("sightings", "detail")])


def test_monotonic_time_trigger() -> None:
    src = sql_text()
    assert "greatest(OLD.last_seen_at, NEW.last_seen_at)" in src
    assert "NEW.first_seen_at := OLD.first_seen_at" in src
    (trig,) = [n for _, n in of_type("CreateTrigStmt")]
    assert trig.relation.relname == "sightings"
