"""scripts/db_migrate.py and scripts/reset.py without a database (M1-INT-03)."""

import db_migrate
import pytest
import reset


@pytest.fixture(autouse=True)
def no_connect(monkeypatch: pytest.MonkeyPatch):
    def refuse(url):
        raise AssertionError("tests must not connect")

    monkeypatch.setattr(db_migrate, "connect", refuse)


def test_migration_files_are_found_in_order() -> None:
    names = [p.name for p in db_migrate.migration_files()]
    assert names[0] == "0001_init.sql"
    assert names == sorted(names)


@pytest.mark.parametrize("schema", ["public", "test"])
def test_allowed_schemas(schema) -> None:
    assert db_migrate.check_schema(schema) == schema


@pytest.mark.parametrize("schema", ["auth", "storage", "Test", "test; drop", ""])
def test_other_schemas_refused(schema) -> None:
    with pytest.raises(SystemExit):
        db_migrate.check_schema(schema)


def test_migrate_cli_rejects_unknown_schema() -> None:
    with pytest.raises(SystemExit):
        db_migrate.main(["--schema", "auth"])


@pytest.mark.parametrize("schema", ["public", "auth", "extensions"])
def test_reset_refuses_any_schema_but_test(schema, monkeypatch, capsys) -> None:
    monkeypatch.setattr(reset, "run", lambda *a, **k: pytest.fail("reset must not run"))
    assert reset.main(["--schema", schema]) == 2
    assert "refusing" in capsys.readouterr().err


def test_run_refuses_reset_of_public() -> None:
    with pytest.raises(SystemExit, match="only|but test"):
        db_migrate.run("public", reset=True)


def test_reset_defaults_to_test(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(reset, "run", lambda schema, **k: calls.append((schema, k)) or 0)
    assert reset.main([]) == 0
    assert calls == [("test", {"reset": True})]


def test_missing_database_url_exits_without_connecting(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)  # no .env here
    with pytest.raises(SystemExit, match="DATABASE_URL is not set"):
        db_migrate.run("test")


def test_redact_hides_url_and_password() -> None:
    url = "postgresql://postgres.fake:fake-pass-123@localhost:5432/postgres"
    msg = f"failed for {url}; password fake-pass-123 rejected"
    out = db_migrate.redact(msg, url)
    assert "fake-pass-123" not in out and url not in out
