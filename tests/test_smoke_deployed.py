"""scripts/smoke_deployed.py, offline: a fake transport stands in for HTTP; no real URL is called."""

import http.server
import importlib.util
import json
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("smoke_deployed", ROOT / "scripts/smoke_deployed.py")
sd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sd)

BASE = "https://example.invalid"
TOKEN = "tok-SECRET-123"
HEALTH = {"status": "ok", "contract_version": "0.2.0", "db": "configured"}
ANSWER = {"outcome": "answered", "answer": "Your keys were on the kitchen counter."}


class FakeTransport:
    def __init__(self, routes: dict[tuple[str, str], tuple[int, object]]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        status, payload = self.routes.get((method, url.removeprefix(BASE)), (404, {}))
        if isinstance(payload, Exception):
            raise payload
        return status, json.dumps(payload).encode()


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    p = tmp_path / ".env.demo"
    p.write_text(f"# demo\nOTHER=x\nDEMO_TOKEN='{TOKEN}'\n", encoding="utf-8")
    return p


def _run(token_file, routes, capsys, url=BASE):
    fake = FakeTransport(routes)
    rc = sd.main(["--url", url, "--token-file", str(token_file)], send=fake)
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err  # the token is never printed
    return rc, out.out, fake


def test_all_pass(token_file, capsys) -> None:
    routes = {
        ("GET", "/api/v1/health"): (200, HEALTH),
        ("POST", "/api/v1/assistant/query"): (200, ANSWER),
    }
    rc, out, fake = _run(token_file, routes, capsys, url=BASE + "/")
    assert rc == 0
    assert "PASS health: status ok, contract_version 0.2.0" in out
    assert "PASS query" in out
    method, url, headers, body = fake.calls[1]
    assert method == "POST"
    assert url == BASE + "/api/v1/assistant/query"
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(body) == {"text": "Where are my keys?", "input_mode": "typed"}
    assert "Authorization" not in fake.calls[0][2]  # health is unauthenticated


@pytest.mark.parametrize("status", [404, 405])
def test_query_route_missing_is_a_skip(token_file, capsys, status) -> None:
    routes = {
        ("GET", "/api/v1/health"): (200, HEALTH),
        ("POST", "/api/v1/assistant/query"): (status, {"error": {"code": "NOT_FOUND"}}),
    }
    rc, out, _ = _run(token_file, routes, capsys)
    assert rc == 0
    assert "query route not deployed yet" in out


@pytest.mark.parametrize(
    "health",
    [
        (503, HEALTH),
        (200, {**HEALTH, "status": "degraded"}),
        (200, {"status": "ok"}),
        (200, {**HEALTH, "contract_version": "9.9.9"}),
    ],
)
def test_health_failures(token_file, capsys, health) -> None:
    routes = {
        ("GET", "/api/v1/health"): health,
        ("POST", "/api/v1/assistant/query"): (200, ANSWER),
    }
    rc, out, _ = _run(token_file, routes, capsys)
    assert rc == 1
    assert "FAIL health" in out


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ((200, {"outcome": "no_match", "answer": "I haven't seen them."}), "outcome 'no_match'"),
        ((200, {"outcome": "answered", "answer": "  "}), "empty answer"),
        ((401, {"error": {"code": "UNAUTHORIZED"}}), "HTTP 401 (UNAUTHORIZED)"),
        ((500, "oops"), "HTTP 500"),
    ],
)
def test_query_failures(token_file, capsys, query, message) -> None:
    routes = {("GET", "/api/v1/health"): (200, HEALTH), ("POST", "/api/v1/assistant/query"): query}
    rc, out, _ = _run(token_file, routes, capsys)
    assert rc == 1
    assert f"FAIL query: {message}" in out


def test_network_error_does_not_leak_or_crash(token_file, capsys) -> None:
    routes = {
        ("GET", "/api/v1/health"): (0, TimeoutError(f"timed out {TOKEN}")),
        ("POST", "/api/v1/assistant/query"): (0, ConnectionError("refused")),
    }
    rc, out, _ = _run(token_file, routes, capsys)
    assert rc == 1
    assert "FAIL health: TimeoutError" in out
    assert "FAIL query: ConnectionError" in out


def test_missing_token_line(tmp_path, capsys) -> None:
    p = tmp_path / "env"
    p.write_text("OTHER=1\nDEMO_TOKEN=\n", encoding="utf-8")
    rc = sd.main(["--url", BASE, "--token-file", str(p)], send=FakeTransport({}))
    assert rc == 1
    assert "no DEMO_TOKEN= line" in capsys.readouterr().out


def test_missing_token_file(tmp_path, capsys) -> None:
    rc = sd.main(["--url", BASE, "--token-file", str(tmp_path / "nope")], send=FakeTransport({}))
    assert rc == 1
    assert "cannot read token file" in capsys.readouterr().out


@pytest.mark.parametrize(
    "url",
    [
        "http://example.invalid",
        "http://localhost.evil.example",
        "http://127.0.0.1.evil.example",
        "http://localhost@evil.example",
        "https://user:pw@example.invalid",
        "https://example.invalid/?x=1",
        "ftp://example.invalid",
        "https://",
        "https://example.invalid:notaport",
    ],
)
def test_bad_urls_refused_before_token_is_read(tmp_path, url) -> None:
    missing = tmp_path / "absent"  # would print "cannot read token file" if it were read
    with pytest.raises(SystemExit):
        sd.main(["--url", url, "--token-file", str(missing)], send=FakeTransport({}))


@pytest.mark.parametrize(
    "url",
    ["https://example.invalid", "http://localhost:8000", "http://127.0.0.1", "http://[::1]:8000"],
)
def test_good_urls_accepted(url) -> None:
    assert sd.validate_url(url) is None


def _drain(handler) -> None:
    """Read the request body first; replying with it unread can reset the socket on Windows."""
    handler.rfile.read(int(handler.headers.get("Content-Length") or 0))


def _server(handler_cls):
    server = http.server.HTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_real_transport_does_not_follow_redirects() -> None:
    """The real urllib transport, against two loopback servers (no external network)."""
    seen: list[str | None] = []

    class Target(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            _drain(self)
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST

        def log_message(self, *args):
            pass

    target = _server(Target)

    class Redirector(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            _drain(self)
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/steal")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST

        def log_message(self, *args):
            pass

    redirector = _server(Redirector)
    auth = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
    base = f"http://127.0.0.1:{redirector.server_port}"
    try:
        send = sd.urllib_transport(timeout=5)
        assert send("POST", f"{base}/api/v1/assistant/query", auth, b"{}")[0] == 302
        assert send("GET", f"{base}/api/v1/health", auth, None)[0] == 302
        assert seen == []  # the other origin never received a request, so never the token
    finally:
        redirector.shutdown()
        target.shutdown()


def test_redirect_fails_the_check(token_file, capsys) -> None:
    routes = {
        ("GET", "/api/v1/health"): (200, HEALTH),
        ("POST", "/api/v1/assistant/query"): (307, {}),
    }
    rc, out, _ = _run(token_file, routes, capsys)
    assert rc == 1
    assert "FAIL query: HTTP 307" in out


def test_read_token_variants(tmp_path) -> None:
    p = tmp_path / "env"
    p.write_text('export DEMO_TOKEN="abc"\n', encoding="utf-8")
    assert sd.read_token(p) == "abc"


def test_script_mode_skips_when_route_missing(token_file, capsys) -> None:
    fake = FakeTransport({("GET", "/api/v1/health"): (200, HEALTH)})  # query -> 404
    rc = sd.main(["--url", BASE, "--token-file", str(token_file), "--script"], send=fake)
    out = capsys.readouterr().out
    assert rc == 0
    assert "SKIP script: query route not deployed yet" in out
    assert [c[0] for c in fake.calls] == ["GET", "POST"]  # stops after the first 404
    assert TOKEN not in out


def test_strict_script_mode_fails_when_route_missing(token_file, capsys) -> None:
    fake = FakeTransport({("GET", "/api/v1/health"): (200, HEALTH)})  # query -> 404
    argv = ["--url", BASE, "--token-file", str(token_file), "--script", "--strict"]
    rc = sd.main(argv, send=fake)
    out = capsys.readouterr().out
    assert rc == 1
    assert "FAIL script: query route not deployed (HTTP 404)" in out
    assert "SKIP" not in out
    assert TOKEN not in out


def test_script_mode_reports_each_conversation(token_file, tmp_path, capsys) -> None:
    script = tmp_path / "s.json"
    script.write_text(
        json.dumps(
            {
                "conversations": [
                    {
                        "id": "who",
                        "steps": [
                            {
                                "say": "Who is this?",
                                "outcome": "unsupported",
                                "answer": "Sorry, I can't recognize people yet.",
                            }
                        ],
                    },
                    {
                        "id": "keys",
                        "steps": [
                            {
                                "say": "Where are my keys?",
                                "outcome": "answered",
                                "answer": "I last saw the keys {when}.",
                            }
                        ],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    reply = {
        "outcome": "unsupported",
        "answer": "Sorry, I can't recognize people yet.",
        "sources": [],
        "conversation_id": "c1",
        "still_processing": False,
    }
    fake = FakeTransport(
        {
            ("GET", "/api/v1/health"): (200, HEALTH),
            ("POST", "/api/v1/assistant/query"): (200, reply),
        }
    )
    rc = sd.main(
        ["--url", BASE, "--token-file", str(token_file), "--script", str(script)], send=fake
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert "PASS script who: 1 step(s)" in out
    assert "FAIL script keys: step 1 'Where are my keys?': outcome 'unsupported'" in out
    assert TOKEN not in out


def test_script_mode_unreadable_script(token_file, tmp_path, capsys) -> None:
    fake = FakeTransport({("GET", "/api/v1/health"): (200, HEALTH)})
    rc = sd.main(
        ["--url", BASE, "--token-file", str(token_file), "--script", str(tmp_path / "nope.json")],
        send=fake,
    )
    assert rc == 1
    assert "FAIL script: cannot load" in capsys.readouterr().out


def test_answer_pattern_when() -> None:
    pattern = sd.answer_pattern("I last saw the mug {when}.")
    for ok in (
        "at 3:10 PM",
        "yesterday at 12:05 AM",
        "on Monday at 9:00 AM",
        "on November 20 at 8:00 AM",
    ):
        assert pattern.fullmatch(f"I last saw the mug {ok}.")
    assert not pattern.fullmatch("I last saw the mug soon.")
    assert sd.answer_pattern("I last saw the mug {when}.", "at 1:00 AM").fullmatch(
        "I last saw the mug at 1:00 AM."
    )
    assert not sd.answer_pattern("x {when}.", "at 1:00 AM").fullmatch("x at 1:01 AM.")
