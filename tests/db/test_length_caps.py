"""Length caps on schema_migrations.version and on each attribute (#144, 0003_length_caps.sql).

Offline: the SQL is parsed with pglast, including the ALTER TABLE statements inside the
guarded DO blocks; nothing connects to a database. The live test at the end is marked
``db`` and uses the ``test`` schema only.
"""

import json
import re
from pathlib import Path

import db_migrate
import pytest
import seed
from pglast import parse_plpgsql, parse_sql
from pglast.parser import parse_sql_json
from pydantic import ValidationError
from secondlook_shared.contracts import ParsedQuestion
from secondlook_shared.contracts import _base as caps

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "db" / "migrations"
MIGRATION = MIGRATIONS / "0003_length_caps.sql"
ATTRIBUTE_TABLES = {"sightings", "searches", "messages"}


def sql_text() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def top_level() -> list[tuple[str, object]]:
    src = sql_text()
    return [(src[r.stmt_location : r.stmt_location + r.stmt_len], r.stmt) for r in parse_sql(src)]


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def embedded(src: str) -> list[str]:
    """SQL statements inside one DO block (guards and the statements they protect)."""
    out = []
    for d in walk(parse_plpgsql(src)):
        expr = d.get("PLpgSQL_expr")
        if expr and expr.get("parseMode", 0) == 0:
            out.append(expr["query"])
    return out


def constraints() -> dict[str, tuple[str, str, str]]:
    """constraint name -> (table, CHECK source, guard source) for each ALTER TABLE."""
    out = {}
    for src, _ in top_level():
        for stmt in embedded(src):
            if not stmt.startswith("ALTER TABLE"):
                continue
            (raw,) = parse_sql(stmt)
            (cmd,) = raw.stmt.cmds
            con = cmd.def_
            assert type(con).__name__ == "Constraint" and con.contype.name == "CONSTR_CHECK"
            check = re.search(r"CHECK \((.*)\)\s*$", stmt, re.DOTALL).group(1)
            out[con.conname] = (raw.stmt.relation.relname, check, src)
    return out


def attribute_tables_in_init() -> set[str]:
    init = (MIGRATIONS / "0001_init.sql").read_text(encoding="utf-8")
    found = set()
    for raw in parse_sql(init):
        if type(raw.stmt).__name__ == "CreateStmt":
            cols = {getattr(e, "colname", None) for e in raw.stmt.tableElts}
            if "attributes" in cols:
                found.add(raw.stmt.relation.relname)
    return found


# ---------------------------------------------------------------- shape


def test_file_is_numbered_after_the_vision_role() -> None:
    names = sorted(p.name for p in MIGRATIONS.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    assert names[:3] == ["0001_init.sql", "0002_vision_ro_role.sql", MIGRATION.name]


def test_only_do_blocks_at_top_level() -> None:
    stmts = top_level()
    assert stmts
    for src, node in stmts:
        assert type(node).__name__ == "DoStmt", src[:60]


def test_every_constraint_is_guarded_in_the_current_schema() -> None:
    """Re-runs are no-ops: each ADD CONSTRAINT sits behind a lookup of that exact name,
    on that table, in current_schema() (public and test each get their own)."""
    found = constraints()
    assert len(found) == 1 + len(ATTRIBUTE_TABLES)
    for name, (table, _check, src) in found.items():
        assert "IF NOT EXISTS" in src and "FROM pg_constraint" in src, name
        assert f"c.conname = '{name}'" in src, name
        assert f"r.relname = '{table}'" in src, name
        assert "n.nspname = current_schema()" in src, name


def test_no_schema_names_and_nothing_destructive() -> None:
    code = re.sub(r"--[^\n]*", "", sql_text())
    assert not re.search(r"\b(public|test)\.\w", code)
    assert not re.search(r"\b(DROP|TRUNCATE|DELETE|UPDATE|INSERT|GRANT|NOT VALID)\b", code)
    for stmt in (s for src, _ in top_level() for s in embedded(src)):
        for d in walk(json.loads(parse_sql_json(stmt))):
            rv = d.get("RangeVar")
            if rv:
                assert "schemaname" not in rv, stmt[:60]


# ---------------------------------------------------------------- caps mirror the code


def test_version_cap_matches_db_migrate() -> None:
    table, check, _ = constraints()["schema_migrations_version_length"]
    assert table == "schema_migrations"
    assert check == f"char_length(version) BETWEEN 1 AND {db_migrate.VERSION_MAX_LENGTH}"


def test_every_migration_name_fits_the_version_cap() -> None:
    for path in db_migrate.migration_files():
        assert 1 <= len(path.stem) <= db_migrate.VERSION_MAX_LENGTH, path.name


def test_every_attributes_column_is_capped() -> None:
    assert attribute_tables_in_init() == ATTRIBUTE_TABLES
    capped = {t for n, (t, _, _) in constraints().items() if n.endswith("_attribute_length")}
    assert capped == ATTRIBUTE_TABLES
    for table in ATTRIBUTE_TABLES:
        assert f"{table}_attribute_length" in constraints()


@pytest.mark.parametrize("table", sorted(ATTRIBUTE_TABLES))
def test_attribute_caps_match_contracts(table) -> None:
    _, check, _ = constraints()[f"{table}_attribute_length"]
    assert f"cardinality(attributes) > {caps.MAX_ATTRIBUTES}" in check
    # Every allowed position is checked, none beyond.
    positions = {int(i) for i in re.findall(r"attributes\[(\d+)\]", check)}
    assert positions == set(range(1, caps.MAX_ATTRIBUTES + 1))
    for i in positions:
        assert (
            f"coalesce(char_length(attributes[{i}]) BETWEEN 1 AND "
            f"{caps.ATTRIBUTE_MAX_LENGTH}, false)" in check
        )
    # No other length number sneaks in below the contract cap.
    numbers = {int(n) for n in re.findall(r"BETWEEN 1 AND (\d+)", check)}
    assert numbers == {caps.ATTRIBUTE_MAX_LENGTH}


def test_the_three_attribute_checks_are_identical() -> None:
    checks = {constraints()[f"{t}_attribute_length"][1] for t in ATTRIBUTE_TABLES}
    assert len(checks) == 1


def test_no_check_branch_can_yield_null() -> None:
    """A CHECK passes on NULL, so every element test is wrapped in coalesce(..., false)."""
    _, check, _ = constraints()["sightings_attribute_length"]
    assert check.startswith("CASE") and check.rstrip().endswith("END")
    bare = re.findall(r"(?<!coalesce\()char_length\(attributes\[\d+\]\)", check)
    assert bare == []


def test_contract_accepts_exactly_what_the_db_accepts() -> None:
    """The DB cap is not below the code's: a max-length, max-count list validates."""
    longest = ["a" * caps.ATTRIBUTE_MAX_LENGTH] * caps.MAX_ATTRIBUTES
    assert ParsedQuestion(intent="find_item", item="keys", attributes=longest, parser="rules")
    with pytest.raises(ValidationError):
        ParsedQuestion(
            intent="find_item",
            item="keys",
            attributes=["a" * (caps.ATTRIBUTE_MAX_LENGTH + 1)],
            parser="rules",
        )


def test_seed_attributes_fit() -> None:
    for row in seed.DEMO:
        attributes = row[3]
        assert len(attributes) <= caps.MAX_ATTRIBUTES, row[0]
        for a in attributes:
            assert 1 <= len(a) <= caps.ATTRIBUTE_MAX_LENGTH, (row[0], a)


# ---------------------------------------------------------------- live (test schema only)


@pytest.mark.db
def test_caps_enforced_on_test_schema() -> None:
    import psycopg

    assert db_migrate.run("test", reset=True) == 0
    assert db_migrate.run("test") == 0  # second apply is a no-op
    ok = "a" * caps.ATTRIBUTE_MAX_LENGTH
    with db_migrate.connect(db_migrate.database_url()) as conn:
        names = {
            r[0]
            for r in conn.execute(
                "SELECT c.conname FROM pg_constraint c JOIN pg_namespace n "
                "ON n.oid = c.connamespace WHERE n.nspname = 'test' AND c.conname LIKE %s",
                ("%_length",),
            )
        }
        assert set(constraints()) <= names

        conv = conn.execute(
            "INSERT INTO test.conversations DEFAULT VALUES RETURNING conversation_id"
        ).fetchone()[0]

        def search(attributes) -> None:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO test.searches (conversation_id, item, attributes, active) "
                    "VALUES (%s, 'keys', %s, false)",
                    (conv, attributes),
                )

        search([])
        search([ok] * caps.MAX_ATTRIBUTES)
        for bad in (
            [ok + "a"],
            [""],
            ["red", None],
            ["a", "b", "c", "d"],
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                search(bad)
        # Non-1 lower bound and two dimensions are refused too.
        for literal in ("'[2:2]={red}'", "'{{red},{big}}'"):
            with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                conn.execute(
                    "INSERT INTO test.searches (conversation_id, item, attributes, active) "
                    f"VALUES (%s, 'keys', {literal}::text[], false)",
                    (conv,),
                )

        long_version = "9" * (db_migrate.VERSION_MAX_LENGTH + 1)
        for bad_version in ("", long_version):
            with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                conn.execute(
                    "INSERT INTO test.schema_migrations (version) VALUES (%s)", (bad_version,)
                )


def preflight_sql(schema: str) -> str:
    """The read-only pre-check from db/migrations/README.md, pointed at ``schema``."""
    readme = (MIGRATIONS / "README.md").read_text(encoding="utf-8")
    (query,) = re.findall(r"```sql\n(.*?)```", readme, re.DOTALL)
    return query.replace("public.", f"{schema}.")


def test_preflight_query_covers_every_check_condition() -> None:
    query = preflight_sql("public")
    parse_sql(query)
    for table in ATTRIBUTE_TABLES:
        assert f"public.{table} s" in query
    assert query.count("array_lower(s.attributes, 1) <> 1") == len(ATTRIBUTE_TABLES)
    assert query.count("array_position(s.attributes, NULL) IS NOT NULL") == len(ATTRIBUTE_TABLES)
    assert query.count(f"cardinality(s.attributes) > {caps.MAX_ATTRIBUTES}") == len(
        ATTRIBUTE_TABLES
    )
    cap = f"char_length(a) NOT BETWEEN 1 AND {caps.ATTRIBUTE_MAX_LENGTH}"
    assert query.count(cap) == len(ATTRIBUTE_TABLES)
    assert f"NOT BETWEEN 1 AND {db_migrate.VERSION_MAX_LENGTH}" in query


@pytest.mark.db
def test_preflight_counts_every_row_0003_would_reject() -> None:
    """Yosief's probe on #167: a row at migration 0002 that 0003 rejects must be counted."""
    import psycopg
    from psycopg import sql

    files = db_migrate.migration_files()
    before = [p for p in files if p.name < MIGRATION.name]
    with db_migrate.connect(db_migrate.database_url()) as conn:
        with conn.transaction():
            conn.execute("DROP SCHEMA IF EXISTS test CASCADE")
            conn.execute("CREATE SCHEMA test")
            conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier("test")))
            for path in before:
                conn.execute(path.read_text(encoding="utf-8"))
        conv = conn.execute(
            "INSERT INTO conversations DEFAULT VALUES RETURNING conversation_id"
        ).fetchone()[0]
        bad = ["'[2:2]={red}'", "ARRAY[repeat('a', 41)]", "ARRAY['red', NULL]", "ARRAY['']"]
        for literal in bad:
            conn.execute(
                "INSERT INTO searches (conversation_id, item, attributes, active) "
                f"VALUES (%s, 'keys', {literal}::text[], false)",
                (conv,),
            )
        conn.execute(
            "INSERT INTO searches (conversation_id, item, attributes, active) "
            "VALUES (%s, 'keys', ARRAY['red'], false)",
            (conv,),
        )
        counts = dict(conn.execute(preflight_sql("test")).fetchall())
        assert counts == {
            "schema_migrations": 0,
            "sightings": 0,
            "searches": len(bad),
            "messages": 0,
        }
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(MIGRATION.read_text(encoding="utf-8"))
