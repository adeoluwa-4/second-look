"""The vision worker's read-only role (db/migrations/0002_vision_ro_role.sql, #58 Option A).

Offline: the SQL is parsed with pglast, including the statements built inside DO blocks;
nothing connects to a database. The live test at the end is marked ``db`` and uses the
``test`` schema only.
"""

import re
from pathlib import Path

import pytest
from pglast import parse_sql
from pglast.enums import ObjectType

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "db" / "migrations" / "0002_vision_ro_role.sql"
ROLE = "secondlook_vision_ro"
READABLE = {"room_references", "reference_state"}  # not rooms (Ali on #58)


def sql_text() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def code_only() -> str:
    """The SQL without ``--`` comments (the header mentions PASSWORD and INSERT in prose)."""
    return re.sub(r"--[^\n]*", "", sql_text())


def top_level() -> list:
    return [raw.stmt for raw in parse_sql(sql_text())]


def dynamic() -> list:
    """Statements built with EXECUTE format(...) inside DO blocks, parsed with a sample
    argument (``%I`` -> a table or schema name)."""
    out = []
    for template in re.findall(r"'((?:GRANT|CREATE POLICY|REVOKE)[^']*)'", code_only()):
        out += [raw.stmt for raw in parse_sql(template.replace("%I", "rooms"))]
    return out


def all_statements() -> list:
    return top_level() + dynamic()


def grants() -> list:
    return [s for s in all_statements() if type(s).__name__ == "GrantStmt"]


def test_file_follows_the_migration_numbering() -> None:
    names = sorted(p.name for p in MIGRATION.parent.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    assert names[:2] == ["0001_init.sql", "0002_vision_ro_role.sql"]


def test_only_select_grants_and_schema_usage() -> None:
    found = grants()
    assert found, "no GRANT found"
    for g in found:
        assert g.is_grant, "REVOKE is not expected here"
        assert g.privileges is not None, "GRANT ALL is not allowed"  # None means ALL
        privileges = {p.priv_name.upper() for p in g.privileges}
        grantees = {r.rolename for r in g.grantees}
        assert grantees == {ROLE}
        if g.objtype == ObjectType.OBJECT_SCHEMA:
            assert privileges == {"USAGE"}
        else:
            assert g.objtype == ObjectType.OBJECT_TABLE
            assert privileges == {"SELECT"}
            assert {o.relname for o in g.objects} <= READABLE


def test_schema_usage_is_granted() -> None:
    assert any(g.objtype == ObjectType.OBJECT_SCHEMA for g in grants())


def test_select_covers_exactly_the_reference_tables() -> None:
    tables = {
        o.relname for g in grants() if g.objtype == ObjectType.OBJECT_TABLE for o in g.objects
    }
    assert tables == READABLE


@pytest.mark.parametrize(
    "word",
    ["INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER", "ALL", "PASSWORD"],
)
def test_no_write_privilege_or_password_in_the_code(word) -> None:
    assert not re.search(rf"\b{word}\b", code_only(), re.IGNORECASE), word


def test_no_default_privileges_ownership_or_membership() -> None:
    for s in all_statements():
        kind = type(s).__name__
        assert kind not in ("AlterDefaultPrivilegesStmt", "GrantRoleStmt", "AlterOwnerStmt"), kind


def test_policies_are_select_only_for_the_role() -> None:
    policies = [s for s in all_statements() if type(s).__name__ == "CreatePolicyStmt"]
    assert policies
    for p in policies:
        assert p.cmd_name == "select" and p.permissive
        assert {r.rolename for r in p.roles} == {ROLE}
    assert set(re.findall(r"ARRAY\[([^\]]*)\]", code_only())[0].replace("'", "").split(", ")) == (
        READABLE
    )


def test_role_creation_is_guarded_and_least_privilege() -> None:
    src = code_only()
    assert "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'secondlook_vision_ro')" in src
    for flag in ("NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOREPLICATION", "NOBYPASSRLS"):
        assert flag in src
    assert "ALTER ROLE secondlook_vision_ro SET default_transaction_read_only = on" in src


def test_policy_creation_is_guarded_per_schema() -> None:
    src = code_only()
    assert "FROM pg_policies" in src and "schemaname = current_schema()" in src


def test_no_schema_qualified_names() -> None:
    """search_path decides the schema, so one file serves public and test (like 0001)."""
    assert not re.search(r"\b(public|test)\.\w", code_only())
    for s in all_statements():
        for o in getattr(s, "objects", None) or ():
            assert getattr(o, "schemaname", None) is None


@pytest.mark.db
def test_role_reads_references_and_cannot_write() -> None:
    import db_migrate
    import psycopg

    assert db_migrate.run("test", reset=True) == 0
    assert db_migrate.run("test") == 0  # idempotent
    with db_migrate.connect(db_migrate.database_url()) as conn:
        conn.execute("SET search_path TO test")
        conn.execute("INSERT INTO rooms (name) VALUES ('Kitchen')")
        conn.execute(
            "INSERT INTO room_references (room_id, embedding, model) "
            "SELECT room_id, array_fill(0.1::float4, ARRAY[384]), 'test' FROM rooms"
        )
        try:
            with conn.transaction():
                conn.execute(f"SET LOCAL ROLE {ROLE}")
                # RLS policy: the role sees the rows, not an empty table.
                assert conn.execute("SELECT count(*) FROM room_references").fetchone()[0] == 1
                conn.execute("SELECT refs_version FROM reference_state WHERE singleton")
                for forbidden in (
                    "SELECT count(*) FROM rooms",
                    "INSERT INTO rooms (name) VALUES ('Hall')",
                    "UPDATE reference_state SET refs_version = refs_version + 1",
                    "DELETE FROM room_references",
                    "SELECT count(*) FROM frames",
                ):
                    # one savepoint per probe
                    with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                        conn.execute(forbidden)
        except psycopg.errors.InsufficientPrivilege as exc:
            if "permission denied to set role" in str(exc):
                pytest.skip("this login cannot SET ROLE to the vision role")
            raise
