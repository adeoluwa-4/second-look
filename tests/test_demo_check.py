"""scripts/demo_check.py (M5-INT-02 prep, #120), offline: a fake transport stands in for
HTTP; no real URL, no Modal call, no deploy."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_check", ROOT / "scripts/demo_check.py")
dc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dc)

BASE = "https://example.invalid"
TOKEN = "tok-SECRET-456"
VERSION = dc._load_smoke().expected_contract_version()
HEALTH = {
    "status": "ok",
    "contract_version": VERSION,
    "db": "configured",
    "db_ping": "ok",
    "db_ping_ms": 12,
    "workers": {"vision": "modal", "vision_state": "warm"},
}
WHO = {
    "outcome": "unsupported",
    "answer": "Sorry, I can't recognize people yet.",
    "sources": [],
    "conversation_id": "c1",
    "has_more_matches": False,
    "still_processing": False,
}


class FakeTransport:
    def __init__(self, routes) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str]] = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url.removeprefix(BASE)))
        status, payload = self.routes.get((method, url.removeprefix(BASE)), (404, {}))
        if isinstance(payload, Exception):
            raise payload
        return status, json.dumps(payload).encode()


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    p = tmp_path / ".env.demo"
    p.write_text(f"DEMO_TOKEN={TOKEN}\n", encoding="utf-8")
    return p


@pytest.fixture
def script(tmp_path: Path) -> Path:
    p = tmp_path / "s.json"
    step = {"say": "Who is this?", "outcome": "unsupported", "answer": WHO["answer"]}
    p.write_text(json.dumps({"conversations": [{"id": "who", "steps": [step]}]}), "utf-8")
    return p


def _run(token_file, script, fake, *extra) -> int:
    argv = ["--url", BASE, "--token-file", str(token_file), "--script", str(script), *extra]
    return dc.main(argv, send=fake)


def test_all_steps_pass_and_report_warm_state(token_file, script, capsys) -> None:
    fake = FakeTransport(
        {
            ("GET", "/api/v1/health"): (200, HEALTH),
            ("POST", "/api/v1/assistant/query"): (200, WHO),
        }
    )
    assert _run(token_file, script, fake) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"PASS health: status ok, contract_version {VERSION}")
    assert "PASS script who: 1 step(s)" in out
    # Warm state comes from the repo's infra files: PASS during the demo freeze (#154),
    # WARN after P1 sets 0 again. tests/test_warm_containers.py pins the values.
    warm = dc.warm_lines()
    for line in warm:
        assert line in out
    assert "NOTE spend: check the Modal workspace spend limit" in out
    # The summary is the last line; warnings only count when a container is cold.
    warnings = sum(line.startswith("WARN") for line in warm)
    summary = "PASS demo check" + (f" with {warnings} warning(s)" if warnings else "")
    assert out.splitlines()[-1] == summary
    assert TOKEN not in out


def test_only_get_and_query_requests_are_sent(token_file, script) -> None:
    fake = FakeTransport(
        {
            ("GET", "/api/v1/health"): (200, HEALTH),
            ("POST", "/api/v1/assistant/query"): (200, WHO),
        }
    )
    _run(token_file, script, fake)
    assert {c for c in fake.calls} <= {
        ("GET", "/api/v1/health"),
        ("POST", "/api/v1/assistant/query"),
    }


def test_no_script_sends_only_the_health_check(token_file, script, capsys) -> None:
    fake = FakeTransport({("GET", "/api/v1/health"): (200, HEALTH)})
    assert _run(token_file, script, fake, "--no-script") == 0
    assert fake.calls == [("GET", "/api/v1/health")]
    assert "SKIP script: --no-script" in capsys.readouterr().out


def test_health_failure_fails_the_check(token_file, script, capsys) -> None:
    fake = FakeTransport({("GET", "/api/v1/health"): (503, {"status": "down"})})
    assert _run(token_file, script, fake, "--no-script") == 1
    out = capsys.readouterr().out
    assert "FAIL health: HTTP 503" in out and out.rstrip().endswith("FAIL demo check")


def test_network_error_names_only_the_exception(token_file, script, capsys) -> None:
    fake = FakeTransport({("GET", "/api/v1/health"): (0, ConnectionRefusedError("x"))})
    assert _run(token_file, script, fake, "--no-script") == 1
    assert "FAIL health: ConnectionRefusedError" in capsys.readouterr().out


def test_script_failure_fails_the_check(token_file, script, capsys) -> None:
    wrong = {**WHO, "outcome": "answered"}
    fake = FakeTransport(
        {
            ("GET", "/api/v1/health"): (200, HEALTH),
            ("POST", "/api/v1/assistant/query"): (200, wrong),
        }
    )
    assert _run(token_file, script, fake) == 1
    assert "FAIL script who" in capsys.readouterr().out


@pytest.mark.parametrize("status", [404, 405])
def test_missing_query_route_fails_the_default_run(token_file, script, capsys, status) -> None:
    """Review of #127: a 404/405 from /assistant/query must not pass as SKIP."""
    fake = FakeTransport(
        {
            ("GET", "/api/v1/health"): (200, HEALTH),
            ("POST", "/api/v1/assistant/query"): (status, {}),
        }
    )
    assert _run(token_file, script, fake) == 1
    out = capsys.readouterr().out
    assert f"FAIL script: query route not deployed (HTTP {status})" in out
    assert "SKIP script" not in out
    assert out.rstrip().endswith("FAIL demo check")


def test_bad_url_is_refused_before_any_request(token_file) -> None:
    fake = FakeTransport({})
    with pytest.raises(SystemExit):
        dc.main(["--url", "http://example.invalid", "--token-file", str(token_file)], send=fake)
    assert fake.calls == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("@app.cls(gpu='L4', min_containers=0)\nclass A: ...\n", [0]),
        ("N = 1\n@app.cls(min_containers=N)\nclass A: ...\n", [1]),
        ("@app.function(min_containers=f())\ndef a(): ...\n", [None]),
        ("@app.function(gpu='L4')\ndef a(): ...\n", []),
    ],
)
def test_min_containers_is_read_without_importing(tmp_path, source, expected) -> None:
    p = tmp_path / "m.py"
    p.write_text("import modal\n" + source, encoding="utf-8")  # never imported
    assert dc.min_containers(p) == expected


def test_warm_lines(tmp_path) -> None:
    def file(text: str) -> Path:
        p = tmp_path / f"f{len(list(tmp_path.iterdir()))}.py"
        p.write_text(text, encoding="utf-8")
        return p

    lines = dc.warm_lines(
        [
            ("warm one", file("app.cls(min_containers=1)\n"), "x"),
            ("cold one", file("app.cls(min_containers=0)\n"), "first frames fail"),
            ("missing", tmp_path / "nope.py", "x"),
            ("unset", file("app.cls(gpu='L4')\n"), "x"),
        ]
    )
    assert lines[0].startswith("PASS warm warm one:") and "min_containers=1" in lines[0]
    assert lines[1].startswith("WARN warm cold one:") and "first frames fail" in lines[1]
    assert lines[2].startswith("WARN warm missing:") and "not found" in lines[2]
    assert lines[3].startswith("WARN warm unset:") and "Modal default 0" in lines[3]


# --- live state from the health response (#142) -----------------------------


def _live_run(token_file, script, capsys, **changes):
    fake = FakeTransport({("GET", "/api/v1/health"): (200, {**HEALTH, **changes})})
    code = _run(token_file, script, fake, "--no-script")
    assert fake.calls == [("GET", "/api/v1/health")]  # one request for health and live state
    return code, capsys.readouterr().out


def test_live_state_warm_and_db_ok_pass(token_file, script, capsys) -> None:
    code, out = _live_run(token_file, script, capsys)
    assert code == 0
    assert "PASS live db: ping ok (12 ms)" in out and "PASS live vision: warm" in out


@pytest.mark.parametrize("ping", ["timeout", "unreachable", "not_configured"])
def test_db_ping_not_ok_fails_the_check(token_file, script, capsys, ping) -> None:
    code, out = _live_run(token_file, script, capsys, db_ping=ping, db_ping_ms=None)
    assert code == 1
    assert f"FAIL live db: ping '{ping}'" in out and out.rstrip().endswith("FAIL demo check")


@pytest.mark.parametrize("state", ["cold", "unknown", "mock"])
def test_vision_not_warm_warns(token_file, script, capsys, state) -> None:
    workers = {"vision": "modal", "vision_state": state}
    code, out = _live_run(token_file, script, capsys, workers=workers)
    assert code == 0 and f"WARN live vision: '{state}', not 'warm'" in out


def test_backend_without_live_fields_warns(token_file, script, capsys) -> None:
    old = {"status": "ok", "contract_version": VERSION, "db": "configured"}
    fake = FakeTransport({("GET", "/api/v1/health"): (200, old)})
    assert _run(token_file, script, fake, "--no-script") == 0
    assert "WARN live: health has no db_ping or vision_state" in capsys.readouterr().out


def test_live_lines_never_fail_on_odd_bodies() -> None:
    assert dc.live_lines({"workers": "x"})[0].startswith("WARN live:")
    assert dc.live_lines({"db_ping": "ok", "workers": {}})[1].startswith("WARN live vision")


def test_parser_worker_state_is_a_note(token_file, script, capsys) -> None:
    workers = {"vision": "modal", "vision_state": "warm", "text_state": "not_deployed"}
    code, out = _live_run(token_file, script, capsys, workers=workers)
    assert code == 0
    assert "NOTE live text: parser worker not_deployed (questions use the rules parser)" in out
    assert "WARN live" not in out  # a note is not a warning
