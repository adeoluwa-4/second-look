"""scripts/privacy_audit.py (M3-INT-04): every check, offline. No database connection."""

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("privacy_audit", ROOT / "scripts/privacy_audit.py")
pa = importlib.util.module_from_spec(_spec)
sys.modules["privacy_audit"] = pa  # dataclasses resolve annotations through it
_spec.loader.exec_module(pa)
if str(ROOT / "scripts") not in sys.path:  # db_migrate, used by --live
    sys.path.insert(0, str(ROOT / "scripts"))


def statuses(findings, needle: str) -> list[str]:
    return [f.status for f in findings if needle in f.item]


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- the repo itself


def test_repo_passes_offline_audit() -> None:
    findings = pa.run_offline()
    failed = [f for f in findings if f.status == "FAIL"]
    assert not failed, pa.to_markdown(failed)
    checks = {f.check for f in findings}
    assert checks == {"A. Database", "B. Logs", "C. Server disk", "D. Git"}


def test_repo_migrations_are_parsed() -> None:
    sql = (ROOT / "db/migrations/0001_init.sql").read_text(encoding="utf-8")
    columns = {(c.table, c.name): c for c in pa.parse_columns(sql)}
    assert columns[("frames", "error")].type == "text"
    assert pa._capped(columns[("frames", "error")])
    assert columns[("room_references", "embedding")].type == "float4[]"
    assert ("frames", "image") not in columns


# ---------------------------------------------------------------- A. database

CLEAN_SQL = """
CREATE TABLE IF NOT EXISTS frames (
    frame_id uuid PRIMARY KEY,
    error    text CHECK (char_length(error) BETWEEN 1 AND 500),  -- reason only
    bbox     real[] CHECK (bbox IS NULL OR (array_ndims(bbox) = 1 AND cardinality(bbox) = 4)),
    CONSTRAINT x CHECK (true)
);
"""


def test_clean_schema_passes() -> None:
    found = pa.audit_columns(pa.parse_columns(CLEAN_SQL), "sql")
    assert [f.status for f in found] == ["PASS", "PASS", "PASS"]


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE f (frame_id uuid, jpeg bytea);",
        "CREATE TABLE f (frame_id uuid, thing oid);",
        "ALTER TABLE frames ADD COLUMN IF NOT EXISTS payload bytea;",
    ],
)
def test_binary_column_fails(sql: str) -> None:
    found = pa.audit_columns(pa.parse_columns(sql), "sql")
    assert statuses(found, "binary") == ["FAIL"]


@pytest.mark.parametrize("name", ["image_b64", "photo", "audio_clip", "frame_bytes", "base64"])
def test_media_named_column_fails(name: str) -> None:
    sql = f"CREATE TABLE f (id uuid, {name} text CHECK (char_length({name}) < 10));"
    found = pa.audit_columns(pa.parse_columns(sql), "sql")
    assert statuses(found, "named like media") == ["FAIL"]


def test_uncapped_text_is_a_warning_not_a_failure() -> None:
    found = pa.audit_columns(pa.parse_columns("CREATE TABLE m (note text, j jsonb);"), "sql")
    (cap,) = [f for f in found if "length cap" in f.item]
    assert cap.status == "WARN"
    assert "m.note (text)" in cap.detail and "m.j (jsonb)" in cap.detail


def test_comments_do_not_hide_or_invent_columns() -> None:
    sql = "CREATE TABLE f (\n  id uuid, -- photo bytea, later\n  /* jpeg bytea */ n int\n);"
    names = [c.name for c in pa.parse_columns(sql)]
    assert names == ["id", "n"]


def test_missing_migrations_fail(tmp_path: Path) -> None:
    assert [f.status for f in pa.audit_migrations(tmp_path)] == ["FAIL"]


class FakeDb:
    """Answers the audit's three kinds of query; records every statement."""

    def __init__(self, columns, sizes=None, large_objects=0):
        self.columns, self.sizes, self.large_objects = columns, sizes or {}, large_objects
        self.statements = []

    def __call__(self, sql, params):
        self.statements.append((sql, params))
        if "information_schema" in sql:
            return self.columns
        if "pg_largeobject_metadata" in sql:
            return [(self.large_objects,)]
        for (table, column), size in self.sizes.items():
            if f'"{column}"' in sql and f'"{table}"' in sql:
                return [(size,)]
        return [(0,)]


LIVE_COLUMNS = [
    ("frames", "frame_id", "uuid", "uuid"),
    ("frames", "error", "text", "text"),
    ("sightings", "attributes", "ARRAY", "_text"),
]


def test_live_clean_database_passes() -> None:
    db = FakeDb(LIVE_COLUMNS, sizes={("frames", "error"): 120})
    found = pa.audit_live(db, "test")
    assert {f.status for f in found} == {"PASS"}
    assert db.statements[0][1] == ("test",)  # schema is a parameter, not SQL text
    assert any('"test"."frames"' in sql for sql, _ in db.statements)


def test_live_large_stored_value_fails() -> None:
    db = FakeDb(LIVE_COLUMNS, sizes={("frames", "error"): 400_000})
    (big,) = [f for f in pa.audit_live(db, "test") if "largest" in f.item]
    assert big.status == "FAIL" and "frames.error" in big.detail


def test_live_bytea_and_large_objects_fail() -> None:
    db = FakeDb([*LIVE_COLUMNS, ("frames", "blob", "bytea", "bytea")], large_objects=2)
    found = pa.audit_live(db, "test")
    assert statuses(found, "binary") == ["FAIL"]
    assert statuses(found, "large objects") == ["FAIL"]


def test_live_empty_schema_fails() -> None:
    found = pa.audit_live(FakeDb([]), "test")
    assert "FAIL" in {f.status for f in found}


def test_live_refuses_unknown_schema_without_connecting(monkeypatch) -> None:
    import db_migrate

    monkeypatch.setattr(db_migrate, "connect", lambda url: pytest.fail("must not connect"))
    with pytest.raises(SystemExit):
        pa.run_live("prod")


def test_live_error_never_shows_the_url(monkeypatch, capsys) -> None:
    import db_migrate

    url = "postgresql://user:s3cret@db.example:5432/postgres"
    monkeypatch.setattr(db_migrate, "database_url", lambda: url)

    def refuse(u):
        raise RuntimeError(f"could not connect to {u}")

    monkeypatch.setattr(db_migrate, "connect", refuse)
    (finding,) = pa.run_live("test")
    assert finding.status == "FAIL"
    assert "s3cret" not in finding.detail and url not in finding.detail


# ---------------------------------------------------------------- B. logs

LOGS = 'ALLOWED_FIELDS = ("request_id", "status", "frame_id")\n'


def test_clean_logging_passes(tmp_path: Path) -> None:
    write(tmp_path, pa.LOGS_MODULE, LOGS)
    write(
        tmp_path,
        "backend/secondlook_api/routes.py",
        "def f(logger, frame_id):\n"
        "    logger.info('frame %s done', frame_id, extra={'frame_id': frame_id})\n",
    )
    found = pa.audit_logs(tmp_path)
    assert {f.status for f in found} == {"PASS"}


@pytest.mark.parametrize(
    "call",
    [
        "logger.info('got %s', body)",
        "logger.debug('img %r', image_bytes)",
        "log.warning('x', extra={'frame_id': upload})",
        "get_logger().error('bad %s', await request.body())",
        "logging.getLogger('x').info('%s', frame.image)",
        "print(payload)",
    ],
)
def test_body_or_bytes_in_a_log_call_fails(tmp_path: Path, call: str) -> None:
    write(tmp_path, pa.LOGS_MODULE, LOGS)
    write(tmp_path, "backend/secondlook_api/x.py", f"async def f():\n    {call}\n")
    assert statuses(pa.audit_logs(tmp_path), "never receive") == ["FAIL"]


def test_unlisted_extra_key_and_print_warn(tmp_path: Path) -> None:
    write(tmp_path, pa.LOGS_MODULE, LOGS)
    write(
        tmp_path,
        "backend/secondlook_api/x.py",
        "def f(logger):\n    logger.info('x', extra={'user': 'a'})\n    print('started')\n",
    )
    found = pa.audit_logs(tmp_path)
    assert statuses(found, "extra=") == ["WARN"]
    assert statuses(found, "print()") == ["WARN"]


@pytest.mark.parametrize(
    "rel",
    [
        "text/secondlook_text/parse.py",
        "vision/secondlook_vision/worker.py",
        "infra/modal_app.py",
        "shared/secondlook_shared/x.py",
    ],
)
def test_text_vision_and_infra_logs_are_scanned(tmp_path: Path, rel: str) -> None:
    """Ade's #118 review: check B covers every server package, not only the backend."""
    write(tmp_path, pa.LOGS_MODULE, LOGS)
    write(tmp_path, rel, "def f(log, question_body):\n    log.info('q %s', question_body)\n")
    assert statuses(pa.audit_logs(tmp_path), "never receive") == ["FAIL"]


def test_local_entrypoint_print_is_not_a_server_print(tmp_path: Path) -> None:
    write(tmp_path, pa.LOGS_MODULE, LOGS)
    write(
        tmp_path,
        "infra/smoke.py",
        "@app.local_entrypoint()\ndef main():\n    print('result')\n",
    )
    assert statuses(pa.audit_logs(tmp_path), "print()") == ["PASS"]
    write(
        tmp_path,
        "infra/smoke.py",
        "@app.local_entrypoint()\ndef main(image_bytes):\n    print(image_bytes)\n",
    )
    assert statuses(pa.audit_logs(tmp_path), "never receive") == ["FAIL"]


def test_repo_log_scan_covers_every_server_package() -> None:
    assert set(pa.LOG_SCAN_DIRS) == set(pa.SERVER_DIRS)
    assert {"text/secondlook_text", "vision/secondlook_vision", "infra"} <= set(pa.LOG_SCAN_DIRS)


def test_media_field_in_the_allow_list_fails(tmp_path: Path) -> None:
    write(tmp_path, pa.LOGS_MODULE, 'ALLOWED_FIELDS = ("request_id", "body")\n')
    assert statuses(pa.audit_logs(tmp_path), "excludes") == ["FAIL"]


def test_missing_allow_list_fails(tmp_path: Path) -> None:
    assert statuses(pa.audit_logs(tmp_path), "excludes") == ["FAIL"]


def test_repo_allow_list_is_read() -> None:
    assert "request_id" in pa.allowed_log_fields()


# ---------------------------------------------------------------- C. disk


@pytest.mark.parametrize(
    "code",
    [
        "open(p, 'wb').write(data)",
        "open(p, mode='a')",
        "Path(p).write_bytes(data)",
        "import tempfile",
        "from tempfile import NamedTemporaryFile",
        "cv2.imwrite('x.jpg', img)",
        "img.save('frame.jpg')",
        "np.save('x.npy', arr)",
        "shutil.copyfileobj(src, dst)",
    ],
)
def test_disk_write_fails(tmp_path: Path, code: str) -> None:
    write(
        tmp_path,
        "backend/secondlook_api/x.py",
        f"def f(p, data, img, arr, src, dst):\n    {code}\n",
    )
    assert statuses(pa.audit_disk(tmp_path), "file writes") == ["FAIL"]


@pytest.mark.parametrize(
    "code",
    [
        "open(p).read()",
        "open(p, 'rb').read()",
        "buf = io.BytesIO()\n    img.save(buf, format='JPEG')",
        "img.save(io.BytesIO(), format='JPEG')",
        "items.copy()",
    ],
)
def test_reads_and_in_memory_saves_pass(tmp_path: Path, code: str) -> None:
    write(
        tmp_path, "vision/secondlook_vision/x.py", f"import io\ndef f(p, img, items):\n    {code}\n"
    )
    assert statuses(pa.audit_disk(tmp_path), "file writes") == ["PASS"]


def test_modal_stores(tmp_path: Path) -> None:
    write(
        tmp_path,
        "infra/app.py",
        "import modal\n"
        "models = modal.Volume.from_name('secondlook-models')\n"
        "frames = modal.Volume.from_name('frames')\n"
        "q = modal.Queue.from_name('pending')\n",
    )
    found = pa.audit_disk(tmp_path)
    assert statuses(found, "Volumes") == ["FAIL"]
    assert "'frames'" in next(f.detail for f in found if "Volumes" in f.item)
    assert statuses(found, "Modal Dict") == ["FAIL"]


APP_WIRED = """
from .body_limit import BodyLimit
app.add_middleware(
    BodyLimit,
    limits={
        ("POST", f"{API_PREFIX}/vision/frames"): 1,
        ("POST", f"{API_PREFIX}/rooms/{{room_id}}/reference-frames"): 2,
    },
)
"""


def test_spool_guard_detection(tmp_path: Path) -> None:
    assert {f.status for f in pa.audit_spool_guard(tmp_path)} == {"WARN"}
    write(tmp_path, "backend/secondlook_api/body_limit.py", "class BodyLimit: ...\n")
    write(tmp_path, "backend/secondlook_api/app.py", APP_WIRED)
    write(tmp_path, "tests/api/test_intake.py", "# spy on SpooledTemporaryFile\n")
    found = pa.audit_spool_guard(tmp_path)
    assert {f.status for f in found} == {"PASS"}
    assert "tests/api/test_intake.py" in found[2].detail


def test_spool_guard_imported_but_not_installed_is_not_a_pass(tmp_path: Path) -> None:
    """Yosief (#118): an app that only imports BodyLimit must not pass the wiring check."""
    write(tmp_path, "backend/secondlook_api/body_limit.py", "class BodyLimit: ...\n")
    write(tmp_path, "backend/secondlook_api/app.py", "from .body_limit import BodyLimit\n")
    write(tmp_path, "tests/api/test_intake.py", "# spy on SpooledTemporaryFile\n")
    installed, routes, _ = pa.audit_spool_guard(tmp_path)
    assert installed.status == "WARN" and "never installed" in installed.detail
    assert routes.status == "WARN" and "/vision/frames" in routes.detail


def test_spool_guard_reports_an_uncapped_upload_route(tmp_path: Path) -> None:
    write(tmp_path, "backend/secondlook_api/body_limit.py", "class BodyLimit: ...\n")
    frames_only = APP_WIRED.replace(
        '        ("POST", f"{API_PREFIX}/rooms/{{room_id}}/reference-frames"): 2,\n', ""
    )
    write(tmp_path, "backend/secondlook_api/app.py", frames_only)
    installed, routes, _ = pa.audit_spool_guard(tmp_path)
    assert installed.status == "PASS"
    assert routes.status == "WARN"
    assert routes.detail == "no cap for POST /rooms/{room_id}/reference-frames"


def test_guard_is_only_verified_by_running_the_no_spool_tests(capsys) -> None:
    """Without --run-tests the static checks never give the guard a PASS."""
    pa.main([])
    out = capsys.readouterr().out
    assert f"| {pa.SPOOL_VERIFIED} | **UNVERIFIED** | not run: pass --run-tests |" in out


@pytest.mark.parametrize(
    ("code", "summary", "status"),
    [
        (0, "3 passed, 1490 deselected in 2.01s", "PASS"),
        (0, "1 skipped, 1490 deselected in 0.5s", "UNVERIFIED"),  # Yosief's all-skipped probe
        (0, "2 passed, 1 skipped, 1490 deselected in 1.0s", "UNVERIFIED"),
        (5, "1493 deselected in 0.4s", "UNVERIFIED"),
        (1, "1 failed, 2 passed in 1.0s", "FAIL"),
    ],
)
def test_spool_verdict_needs_tests_that_ran_and_passed(code, summary, status) -> None:
    assert pa.spool_status(code, summary) == status


def test_all_skipped_no_spool_suite_is_not_verified(tmp_path: Path) -> None:
    """Yosief's probe: a temporary suite whose only no-spool test is skipped."""
    write(
        tmp_path,
        "tests/api/test_upload.py",
        "import pytest\n\n\n@pytest.mark.skip(reason='x')\ndef test_no_spool():\n    pass\n",
    )
    finding = pa.run_spool_tests(tmp_path)
    assert finding.status == "UNVERIFIED", finding.detail
    assert "1 skipped" in finding.detail


@pytest.mark.parametrize("xfail", [False, True])
def test_no_spool_suite_needs_passing_coverage(tmp_path: Path, xfail: bool) -> None:
    suite = "import pytest\n\ndef test_spool_first():\n    pass\n"
    if xfail:
        suite += "\n@pytest.mark.xfail(reason='known gap')\ndef test_spool_second():\n    assert False\n"
    else:
        suite += "\ndef test_spool_second():\n    pass\n"
    write(tmp_path, "tests/api/test_upload.py", suite)

    finding = pa.run_spool_tests(tmp_path)

    assert finding.status == ("UNVERIFIED" if xfail else "PASS"), finding.detail
    assert ("1 passed, 1 xfailed" if xfail else "2 passed") in finding.detail


# ---------------------------------------------------------------- D. git

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git_repo(path: Path, gitignore: str, tracked: dict[str, str] | None = None) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    write(path, ".gitignore", gitignore)
    for rel, text in (tracked or {}).items():
        write(path, rel, text)
        subprocess.run(["git", "-C", str(path), "add", "-f", rel], check=True)
    return path


@needs_git
def test_repo_gitignore_covers_every_case(tmp_path: Path) -> None:
    repo = git_repo(tmp_path, (ROOT / ".gitignore").read_text(encoding="utf-8"))
    assert [f.status for f in pa.audit_git(repo)] == ["PASS", "PASS"]


@needs_git
def test_lowercase_only_gitignore_fails(tmp_path: Path) -> None:
    repo = git_repo(tmp_path, "*.jpg\n*.png\n")
    (ignore, _) = pa.audit_git(repo)
    assert ignore.status == "FAIL"
    assert ".JPG" in ignore.detail and ".wav" in ignore.detail
    assert ".jpg," not in ignore.detail + ","


@needs_git
def test_tracked_media_fails(tmp_path: Path) -> None:
    repo = git_repo(tmp_path, "", tracked={"docs/shot.PNG": "x"})
    (_, tracked) = pa.audit_git(repo)
    assert tracked.status == "FAIL" and "docs/shot.PNG" in tracked.detail


def test_not_a_git_tree_is_skipped(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(pa, "_git", lambda root, *a: subprocess.CompletedProcess(a, 128, "", ""))
    assert [f.status for f in pa.audit_git(tmp_path)] == ["SKIP"]


# ---------------------------------------------------------------- report


def test_markdown_table_and_exit_code(tmp_path: Path, monkeypatch, capsys) -> None:
    good = [pa.Finding("A. Database", "x", "PASS", "a|b")]
    monkeypatch.setattr(pa, "run_offline", lambda: good)
    out = tmp_path / "table.md"
    assert pa.main(["--markdown", str(out)]) == 0
    assert "a\\|b" in out.read_text(encoding="utf-8")
    assert "summary: PASS 1" in capsys.readouterr().out

    monkeypatch.setattr(pa, "run_offline", lambda: [*good, pa.Finding("B. Logs", "y", "FAIL")])
    assert pa.main([]) == 1
