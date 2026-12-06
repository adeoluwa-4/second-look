"""scripts/post_demo.py, offline: fake Modal and HTTP adapters; modal is never imported."""

import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("post_demo", ROOT / "scripts/post_demo.py")
pd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pd)

BASE = "https://example.invalid"
OLD = "old-SECRET-token-123"
ROOMS = BASE + "/api/v1/rooms"


class FakeModal:
    """Running counts go down by one per poll until zero (``drain_after`` polls)."""

    def __init__(self, running=None, scale_result=0, scale_error=None, secret_error=None):
        self.running_counts = dict(running or {})
        self.scale_result = scale_result
        self.scale_error = scale_error
        self.secret_error = secret_error
        self.scaled: list[str] = []
        self.secret: dict[str, dict[str, str]] = {}
        self.polls: list[str] = []

    def scale_to_zero(self, target):
        if self.scale_error is not None:
            raise self.scale_error
        self.scaled.append(target.name)
        return self.scale_result

    def running(self, target):
        self.polls.append(target.name)
        n = self.running_counts.get(target.name, 0)
        if isinstance(n, Exception):
            raise n
        self.running_counts[target.name] = max(0, n - 1)
        return n

    def update_secret(self, name, key, value):
        if self.secret_error is not None:
            raise self.secret_error
        self.secret.setdefault(name, {})[key] = value


class FakeTransport:
    """Accepts exactly one token on /api/v1/rooms: ``valid()`` (read at call time)."""

    def __init__(self, valid):
        self.valid = valid
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        assert url == ROOMS and method == "GET" and body is None
        ok = headers.get("Authorization") == f"Bearer {self.valid()}"
        return (
            (200, b"[]") if ok else (401, json.dumps({"error": {"code": "UNAUTHORIZED"}}).encode())
        )


@pytest.fixture
def files(tmp_path: Path):
    old = tmp_path / ".env.demo"
    old.write_text(f"DEMO_TOKEN={OLD}\n", encoding="utf-8")
    return old, tmp_path / ".env.demo.new"


def _run(argv, capsys, ops=None, send=None, wait=600.0):
    clock = {"t": 0.0}

    def sleep(s):
        clock["t"] += s

    rc = pd.main(
        argv + ["--wait", str(wait)], send=send, ops=ops, sleep=sleep, clock=lambda: clock["t"]
    )
    out = capsys.readouterr()
    return rc, out.out + out.err


def _secret_value(fake):
    return fake.secret.get("second-look-demo", {}).get("DEMO_TOKEN")


def _apply(files, capsys, fake, send=None, extra=()):
    old, new = files
    send = send or FakeTransport(lambda: _secret_value(fake) or OLD)
    argv = ["--url", BASE, "--token-file", str(old), "--new-token-file", str(new), "--apply"]
    rc, out = _run(argv + list(extra), capsys, ops=fake, send=send)
    assert OLD not in out
    if (value := _secret_value(fake)) is not None:
        assert value not in out  # the new token is never printed
    return rc, out, send


def test_dry_run_prints_plan_and_touches_nothing(files, capsys, monkeypatch) -> None:
    old, new = files
    monkeypatch.setattr(pd, "RealModal", lambda: pytest.fail("dry run must not reach Modal"))
    # Other tests may have imported modal already; a None entry makes any import fail here.
    monkeypatch.setitem(sys.modules, "modal", None)
    rc, out = _run(["--url", BASE, "--token-file", str(old), "--new-token-file", str(new)], capsys)
    assert rc == 0
    assert out.startswith("PLAN (dry run")
    assert "second-look/api min_containers=0" in out
    assert "second-look-vision/VisionWorker min_containers=0" in out
    assert "Modal secret second-look-demo" in out
    assert OLD not in out
    assert not new.exists()


def test_apply_happy_path(files, capsys) -> None:
    fake = FakeModal(running={"api": 2, "VisionWorker": 3})
    rc, out, send = _apply(files, capsys, fake)
    assert rc == 0, out
    assert fake.scaled == ["api", "VisionWorker"]
    token = _secret_value(fake)
    assert token and token != OLD
    new = files[1]
    assert new.read_text(encoding="utf-8") == f"DEMO_TOKEN={token}\n"
    assert "PASS rotate" in out
    assert "PASS drain" in out
    assert "PASS token old: GET /api/v1/rooms -> 401" in out
    assert "PASS token new: GET /api/v1/rooms -> 200" in out
    assert "PASS zero: no running containers (backend 0, vision worker 0)" in out
    assert out.rstrip().endswith("PASS post-demo")
    # The probes run only after the backend drained, and only these two requests are sent.
    assert [c[2]["Authorization"] for c in send.calls] == [f"Bearer {OLD}", f"Bearer {token}"]
    assert out.index("PASS drain") < out.index("PASS token old")


def test_existing_new_token_file_stops_before_any_change(files, capsys) -> None:
    _, new = files
    new.write_text("DEMO_TOKEN=keep-me\n", encoding="utf-8")
    fake = FakeModal()
    rc, out, _ = _apply(files, capsys, fake)
    assert rc == 1
    assert "exists" in out
    assert fake.scaled == [] and fake.secret == {}
    assert new.read_text(encoding="utf-8") == "DEMO_TOKEN=keep-me\n"


def test_secret_failure_keeps_candidate_and_hides_message(files, capsys) -> None:
    fake = FakeModal(secret_error=RuntimeError("boom with value xyz"))
    rc, out, send = _apply(files, capsys, fake)
    assert rc == 1
    assert "FAIL rotate: secret second-look-demo update raised RuntimeError; outcome unknown" in out
    assert "xyz" not in out
    assert files[1].exists()  # kept: the outcome is unknown
    assert "SKIP tokens: skipped" in out
    assert send.calls == []
    assert "PASS rotate" not in out and not out.rstrip().endswith("PASS post-demo")


def test_lost_reply_after_saved_update_keeps_the_live_token(files, capsys) -> None:
    """Modal saved the new token but the reply was lost: the token must stay on disk."""

    class LostReply(FakeModal):
        def update_secret(self, name, key, value):
            super().update_secret(name, key, value)
            raise TimeoutError("reply lost")

    fake = LostReply()
    rc, out, _ = _apply(files, capsys, fake)
    assert rc == 1
    live = _secret_value(fake)
    assert live and files[1].read_text(encoding="utf-8") == f"DEMO_TOKEN={live}\n"
    assert "outcome unknown" in out and "old token is still live" not in out
    assert "Run --verify" in out


@pytest.mark.parametrize(
    "extra",
    [
        ["--interval", "-1"],
        ["--interval", "0"],
        ["--interval", "nan"],
        ["--wait", "-5"],
        ["--wait", "inf"],
        ["--timeout", "0"],
    ],
)
def test_bad_timing_is_rejected_before_any_change(files, capsys, extra) -> None:
    old, new = files
    fake = FakeModal(running={"api": 2, "VisionWorker": 2})
    send = FakeTransport(lambda: OLD)
    argv = ["--url", BASE, "--token-file", str(old), "--new-token-file", str(new), "--apply"]

    def sleep(s):
        raise AssertionError("sleep must not run")

    with pytest.raises(SystemExit) as exc:
        # extra goes last so a bad --wait overrides nothing else
        pd.main(argv + extra, send=send, ops=fake, sleep=sleep, clock=lambda: 0.0)
    assert exc.value.code == 2
    assert fake.scaled == [] and fake.secret == {} and send.calls == []
    assert not new.exists()


def test_old_token_still_accepted_points_to_redeploy(files, capsys) -> None:
    fake = FakeModal()
    # A backend that kept the old secret: the old token works, the new one doesn't.
    rc, out, _ = _apply(files, capsys, fake, send=FakeTransport(lambda: OLD))
    assert rc == 1
    assert "FAIL token old: still accepted (200); redeploy infra/modal_app.py" in out
    assert "FAIL token new: GET /api/v1/rooms -> 401, expected 200" in out


def test_backend_never_drains_skips_token_check(files, capsys) -> None:
    fake = FakeModal(running={"api": 10_000})
    rc, out, send = _apply(files, capsys, fake, extra=["--interval", "100"])
    assert rc == 1
    assert "FAIL drain: backend still running after 600 s" in out
    assert "token check skipped" in out
    assert send.calls == []
    assert "FAIL zero:" in out


def test_unknown_count_is_not_zero(files, capsys) -> None:
    fake = FakeModal(running={"VisionWorker": RuntimeError("no app")})
    rc, out, _ = _apply(files, capsys, fake)
    assert rc == 1
    assert "FAIL zero: after 600 s: backend 0, vision worker unknown" in out


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"scale_error": LookupError("App not found")}, "FAIL scale backend: LookupError"),
        ({"scale_result": 1}, "FAIL scale backend: Modal reports min_containers=1"),
    ],
)
def test_scale_failures_continue_with_rotation(files, capsys, kwargs, message) -> None:
    fake = FakeModal(**kwargs)
    rc, out, _ = _apply(files, capsys, fake)
    assert rc == 1
    assert message in out
    assert "PASS rotate" in out  # the token is rotated even if scaling failed


def test_verify_mode_does_not_scale_or_rotate(files, capsys) -> None:
    old, new = files
    new.write_text("DEMO_TOKEN=new-SECRET-456\n", encoding="utf-8")
    fake = FakeModal()
    send = FakeTransport(lambda: "new-SECRET-456")
    argv = ["--url", BASE, "--token-file", str(old), "--new-token-file", str(new), "--verify"]
    rc, out = _run(argv, capsys, ops=fake, send=send)
    assert rc == 0, out
    assert fake.scaled == [] and fake.secret == {}
    assert "new-SECRET-456" not in out and OLD not in out
    assert "PASS token old" in out and "PASS token new" in out


def test_verify_needs_distinct_tokens(files, capsys) -> None:
    old, new = files
    new.write_text(f"DEMO_TOKEN={OLD}\n", encoding="utf-8")
    argv = ["--url", BASE, "--token-file", str(old), "--new-token-file", str(new), "--verify"]
    rc, out = _run(argv, capsys, ops=FakeModal())
    assert rc == 1
    assert "same token" in out


def test_same_path_for_both_files_is_rejected(files) -> None:
    old, _ = files
    with pytest.raises(SystemExit) as exc:
        pd.main(["--url", BASE, "--token-file", str(old), "--new-token-file", str(old)])
    assert exc.value.code == 2


def test_insecure_url_is_rejected(files) -> None:
    old, new = files
    with pytest.raises(SystemExit):
        pd.main(
            [
                "--url",
                "http://example.invalid",
                "--token-file",
                str(old),
                "--new-token-file",
                str(new),
                "--apply",
            ]
        )


def test_targets_match_infra_files() -> None:
    """The app, function and class names agree with infra/ (read with ast, modal not imported)."""
    app_src = ast.parse((ROOT / "infra/modal_app.py").read_text(encoding="utf-8"))
    app_names = {
        n.args[0].value
        for n in ast.walk(app_src)
        if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "App"
    }
    funcs = {n.name for n in app_src.body if isinstance(n, ast.FunctionDef)}
    assert pd.BACKEND.app in app_names and pd.BACKEND.name in funcs

    vis = ast.parse((ROOT / "infra/modal_vision.py").read_text(encoding="utf-8"))
    consts = {
        n.targets[0].id: n.value.value
        for n in vis.body
        if isinstance(n, ast.Assign)
        and isinstance(n.value, ast.Constant)
        and isinstance(n.targets[0], ast.Name)
    }
    assert (pd.VISION.app, pd.VISION.name) == (consts["APP_NAME"], consts["CLASS_NAME"])
    cls = next(n for n in vis.body if isinstance(n, ast.ClassDef) and n.name == pd.VISION.name)
    assert pd.VISION.stats_method in {n.name for n in cls.body if isinstance(n, ast.FunctionDef)}
    # The secret the backend reads is the one rotated.
    assert f'"{pd.SECRET_NAME}"' in (ROOT / "infra/modal_app.py").read_text(encoding="utf-8")
